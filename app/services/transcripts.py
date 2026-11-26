from html import escape
import json
from pathlib import PureWindowsPath
import re
from urllib.parse import quote

from app.errors import AppError
from app.models.api import ExportFormat, JobSnapshot, JobStatus, TranscribedFile, TranscriptEdits
from app.utils.timestamps import format_timestamp


MEDIA_TYPES = {
    ExportFormat.TXT: "text/plain",
    ExportFormat.SRT: "application/x-subrip; charset=utf-8",
    ExportFormat.VTT: "text/vtt",
    ExportFormat.JSON: "application/json",
}


def completed_transcript(job: JobSnapshot) -> TranscribedFile:
    if job.status != JobStatus.COMPLETED or not isinstance(job.result, TranscribedFile):
        raise AppError(409, "transcript_unavailable", "Wait for the job to complete before opening the transcript")
    return job.result


def apply_edits(job: JobSnapshot, changes: TranscriptEdits) -> TranscribedFile:
    transcript = completed_transcript(job)
    if changes.revision != transcript.revision:
        raise AppError(409, "revision_conflict", "The transcript changed. Load the saved revision before saving again")

    edits = {edit.index: edit.text for edit in changes.edits}
    if len(edits) != len(changes.edits) or max(edits) >= len(transcript.segments):
        raise AppError(422, "invalid_segment_indices", "Each edit must refer to a different existing segment")
    if all(transcript.segments[index].text == text for index, text in edits.items()):
        return transcript

    segments = list(transcript.segments)
    for index, text in edits.items():
        segments[index] = segments[index].model_copy(update={"text": text})
    return transcript.model_copy(update={"segments": segments, "revision": transcript.revision + 1})


def export_content(job: JobSnapshot, format: ExportFormat) -> str:
    transcript = completed_transcript(job)
    if format == ExportFormat.JSON:
        payload = transcript.model_dump(mode="json")
        payload.update(job_id=str(job.id), options=job.options.model_dump(mode="json"))
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    if format == ExportFormat.TXT:
        paragraphs = [segment.text.strip() for segment in transcript.segments if segment.text.strip()]
        return "\n".join(paragraphs) + ("\n" if paragraphs else "")

    is_srt = format == ExportFormat.SRT
    separator = "," if is_srt else "."
    cues = []
    for segment in transcript.segments:
        # Blank lines delimit subtitle cues. Escape markup so edited text stays literal.
        lines = [escape(line.strip(), quote=False) for line in segment.text.splitlines() if line.strip()]
        if not lines:
            continue
        start = format_timestamp(segment.start_ms, separator)
        end = format_timestamp(segment.end_ms, separator)
        fields = [f"{start} --> {end}", *lines]
        if is_srt:
            fields.insert(0, str(len(cues) + 1))
        cues.append("\n".join(fields))
    header = "" if is_srt else "WEBVTT\n\n"
    return header + ("\n\n".join(cues) + "\n\n" if cues else "")


def attachment_name(filename: str, format: ExportFormat) -> str:
    stem = PureWindowsPath(filename).stem
    ascii_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("._-") or "transcript"
    filename = f"{stem}.{format.value}"
    return f"attachment; filename=\"{ascii_stem}.{format.value}\"; filename*=UTF-8''{quote(filename, safe='')}"
