from fractions import Fraction
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import av
import numpy as np
from starlette.testclient import TestClient

from app.config import MIB, Settings
from app.errors import AppError
from app.main import create_app
from app.models.api import (
    JobSnapshot, JobStatus, TranscriptSegment, TranscribedFile, TranscriptionOptions, ValidatedMedia,
)
from app.services.media import AUDIO_RATE, audio_chunks, media_metadata
from app.storage.jobs import JobStore


def discontinuous_audio(rate: int) -> BytesIO:
    result = BytesIO()
    with av.open(result, "w", format="matroska") as container:
        stream = container.add_stream("pcm_s16le", rate=rate)
        for second in (1, 3):
            samples = np.full((1, rate // 2), 4096, dtype=np.int16)
            frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
            frame.sample_rate = rate
            frame.time_base = Fraction(1, rate)
            frame.pts = second * rate
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    result.seek(0)
    return result


class TimelineTests(unittest.TestCase):
    def test_preserves_gaps_when_decoding_and_resampling(self):
        for rate in (16000, 48000):
            with self.subTest(rate=rate):
                audio = discontinuous_audio(rate)
                media = media_metadata("gaps.mkv", audio.getbuffer().nbytes)
                chunks = list(audio_chunks(audio, media, 5, 60, lambda: None, lambda _: None))
                self.assertEqual(chunks[0].start_sample, 0)
                samples = chunks[0].samples
                self.assertAlmostEqual(len(samples) / AUDIO_RATE, 2.5, delta=0.02)
                self.assertGreater(float(samples[AUDIO_RATE // 4]), 0.1)
                self.assertFalse(np.any(samples[AUDIO_RATE: 3 * AUDIO_RATE // 2]))
                self.assertGreater(float(samples[9 * AUDIO_RATE // 4]), 0.1)

    def test_duration_limit_counts_gaps(self):
        audio = discontinuous_audio(16000)
        media = media_metadata("gaps.mkv", audio.getbuffer().nbytes)
        with self.assertRaises(AppError) as failure:
            list(audio_chunks(audio, media, 5, 2, lambda: None, lambda _: None))
        self.assertEqual(failure.exception.code, "audio_too_long")


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="transcriber-regression-"))
        settings = Settings(data_dir=Path(directory), max_file_bytes=2048, max_request_bytes=4096)
        batch_id, job_id = uuid4(), uuid4()
        media = ValidatedMedia(filename="speech.wav", size_bytes=100, extension="wav")
        snapshot = JobSnapshot(id=job_id, batch_id=batch_id, filename=media.filename, options=TranscriptionOptions())
        store = JobStore(settings.data_dir / "transcriber.sqlite3")
        try:
            store.add_batch(batch_id, [snapshot])
            snapshot.finished_at = snapshot.created_at
            snapshot.status = JobStatus.COMPLETED
            snapshot.result = TranscribedFile(
                media=media, duration_ms=1000, source_language="en", language_probability=None,
                segments=[TranscriptSegment(start_ms=0, end_ms=1000, text="Original")],
            )
            store.finish(snapshot)
        finally:
            store.close()
        self.route = f"/api/jobs/{job_id}/transcript"
        self.client = self.enterContext(TestClient(create_app(settings), base_url="http://127.0.0.1"))

    def test_history_and_transcript_require_local_browser_origin(self):
        for route in ("/api/jobs", self.route):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route, headers={"Origin": "https://example.invalid"}).status_code, 403)
                self.assertEqual(self.client.get(route, headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
                response = self.client.get(route, headers={"Origin": "http://127.0.0.1"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(self.client.get("/api/health", headers={"Host": "example.invalid"}).status_code, 400)

    def test_edit_body_limit_with_and_without_declared_length(self):
        content_types = {"Content-Type": "application/json"}
        oversized = b" " * (4 * MIB + 1)
        for content in (oversized, iter((oversized,))):
            response = self.client.patch(self.route, content=content, headers=content_types)
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.json()["code"], "request_too_large")
        valid = self.client.patch(self.route, json={"revision": 1, "edits": [{"index": 0, "text": "Updated"}]})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json()["revision"], 2)
        self.assertEqual(valid.json()["segments"][0]["text"], "Updated")

    def test_upload_rejects_invalid_length_oversize_and_traversal_names(self):
        path = "/api/uploads/validate"
        bad_length = self.client.post(path, files={"files": ("speech.wav", b"data")}, headers={"Content-Length": "invalid"})
        self.assertEqual(bad_length.status_code, 400)
        large_file = self.client.post(path, files={"files": ("speech.wav", b"x" * 2049)})
        self.assertEqual(large_file.status_code, 413)
        unsafe = self.client.post(path, files={"files": ("../speech.wav", b"data")})
        self.assertEqual(unsafe.status_code, 422)
        self.assertEqual(unsafe.json()["code"], "invalid_filename")
