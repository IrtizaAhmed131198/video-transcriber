from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import BinaryIO

import av
import numpy as np

from app.errors import AppError
from app.models.api import ValidatedMedia
from app.utils.paths import display_filename


DEMUXERS = {
    ".mp4": "mov", ".mkv": "matroska", ".mov": "mov", ".webm": "matroska",
    ".mp3": "mp3", ".wav": "wav", ".m4a": "mov",
}
AUDIO_RATE = 16000
TIMESTAMP_TOLERANCE = AUDIO_RATE // 50


@dataclass(frozen=True)
class AudioChunk:
    start_sample: int
    samples: np.ndarray


def reject_external_resource(url: str, flags: int, options: dict):
    raise PermissionError("External media resources are disabled")


def media_metadata(filename: str | None, size: int) -> ValidatedMedia:
    name = display_filename(filename)
    extension = PureWindowsPath(name).suffix.lower()
    if extension not in DEMUXERS:
        raise AppError(415, "unsupported_media_type", "Use MP4, MKV, MOV, WebM, MP3, WAV, or M4A")
    if size == 0:
        raise AppError(422, "empty_file", "The media file is empty")
    return ValidatedMedia(filename=name, size_bytes=size, extension=extension[1:])


@contextmanager
def open_media(source: BinaryIO, media: ValidatedMedia) -> Iterator[av.container.InputContainer]:
    try:
        with av.open(
            source, mode="r", format=DEMUXERS[f".{media.extension}"], metadata_errors="ignore",
            io_open=reject_external_resource, options={"protocol_whitelist": "transcriber_disabled"},
        ) as container:
            if not container.streams.audio:
                raise AppError(422, "missing_audio", "The media has no audio track")
            yield container
    except (av.error.FFmpegError, EOFError, PermissionError):
        raise AppError(422, "invalid_media", "The media is damaged or its audio cannot be decoded") from None


def validate_media(source: BinaryIO, filename: str | None, size: int) -> ValidatedMedia:
    media = media_metadata(filename, size)
    with open_media(source, media) as container:
        frame = next(container.decode(audio=0), None)
        if frame is None or frame.samples <= 0:
            raise AppError(422, "unreadable_audio", "The audio track has no readable samples")
    return media


def audio_chunks(
    source: BinaryIO, media: ValidatedMedia, chunk_seconds: int, max_seconds: int,
    check_cancel: Callable[[], None], on_duration: Callable[[int | None], None],
) -> Iterator[AudioChunk]:
    """Yield mono PCM on the media timeline, with a quiet cut near each chunk boundary."""
    capacity = chunk_seconds * AUDIO_RATE
    buffer = np.empty(capacity, dtype=np.float32)
    silence = np.zeros(AUDIO_RATE, dtype=np.float32)
    offset = filled = total = 0
    decoded_samples = 0
    max_samples = max_seconds * AUDIO_RATE

    def append_samples(samples: np.ndarray) -> Iterator[AudioChunk]:
        nonlocal offset, filled, total
        total += samples.size
        while samples.size:
            take = min(samples.size, capacity - filled)
            buffer[filled:filled + take] = samples[:take]
            filled += take
            samples = samples[take:]
            if filled == capacity:
                window = AUDIO_RATE // 50
                tail = buffer[-2 * AUDIO_RATE:].reshape(-1, window)
                # Prefer a later cut when silence extends across multiple windows.
                quietest = len(tail) - 1 - int(np.argmin(np.mean(tail[::-1] ** 2, axis=1)))
                cut = capacity - 2 * AUDIO_RATE + quietest * window + window // 2
                yield AudioChunk(offset, buffer[:cut].copy())
                filled = capacity - cut
                buffer[:filled] = buffer[cut:]
                offset += cut

    with open_media(source, media) as container:
        stream = container.streams.audio[0]
        if stream.duration and stream.time_base:
            duration_ms = round(stream.duration * stream.time_base * 1000)
        else:
            duration_ms = round(container.duration / 1000) if container.duration else None
        on_duration(duration_ms if duration_ms and duration_ms > 0 else None)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=AUDIO_RATE)
        origin = (round(container.start_time * AUDIO_RATE / av.time_base)
                  if container.start_time is not None else None)

        def frames():
            for frame in container.decode(audio=0):
                check_cancel()
                yield from resampler.resample(frame)
            yield from resampler.resample(None)

        for frame in frames():
            samples = frame.to_ndarray().reshape(-1)
            decoded_samples += samples.size
            start = total
            if frame.pts is not None and frame.time_base is not None:
                timestamp = round(frame.pts * frame.time_base * AUDIO_RATE)
                if origin is None:
                    origin = timestamp - total
                position = timestamp - origin
                if abs(position - total) > TIMESTAMP_TOLERANCE:
                    start = position
            if start + samples.size > max_samples or decoded_samples > max_samples:
                raise AppError(422, "audio_too_long", "The decoded audio exceeds the duration limit")
            while total < start:
                check_cancel()
                yield from append_samples(silence[:min(start - total, AUDIO_RATE)])
            yield from append_samples(samples[max(0, total - start):])
        if total == 0:
            raise AppError(422, "unreadable_audio", "The audio track has no readable samples")
        if filled:
            yield AudioChunk(offset, buffer[:filled].copy())
