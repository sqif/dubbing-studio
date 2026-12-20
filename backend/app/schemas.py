"""Response models (docs/API_CONTRACT.md) and the job row -> Job object conversion."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel

from .languages import is_rtl


class Language(BaseModel):
    code: str
    name: str
    native: str
    rtl: bool


class ErrorInfo(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorInfo


class Job(BaseModel):
    id: str
    status: str
    stage: str
    progress: float
    stage_progress: float
    message: str
    filename: str
    target_language: str
    source_language: Optional[str] = None
    rtl: bool
    duration_sec: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    speakers: Optional[int] = None
    warnings: list[str]
    error: Optional[ErrorInfo] = None
    metrics: Optional[dict[str, Any]] = None
    created_at: str
    updated_at: str
    original_url: str
    result_url: Optional[str] = None
    subtitles_vtt_url: Optional[str] = None
    subtitles_srt_url: Optional[str] = None
    transcript_url: Optional[str] = None


class TranscriptSegment(BaseModel):
    index: int
    speaker: str
    start: float
    end: float
    source_text: str
    translated_text: str
    dub_start: Optional[float] = None
    dub_end: Optional[float] = None
    start_offset: Optional[float] = None
    end_offset: Optional[float] = None
    tempo: Optional[float] = None


class Transcript(BaseModel):
    source_language: Optional[str] = None
    target_language: str
    rtl: bool
    segments: list[TranscriptSegment]


def job_public(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    base = f"/api/jobs/{job_id}"
    done = job["status"] == "completed"
    error = None
    if job["status"] == "failed":
        error = {"code": job.get("error_code") or "INTERNAL_ERROR",
                 "message": job.get("error_message") or "Processing failed."}
    return {
        "id": job_id,
        "status": job["status"],
        "stage": job["stage"],
        "progress": round(float(job.get("progress") or 0.0), 4),
        "stage_progress": round(float(job.get("stage_progress") or 0.0), 4),
        "message": job.get("message") or "",
        "filename": job["filename"],
        "target_language": job["target_language"],
        "source_language": job.get("source_language"),
        "rtl": is_rtl(job["target_language"]),
        "duration_sec": round(float(job["duration_sec"]), 3) if job.get("duration_sec") is not None else None,
        "width": job.get("width"),
        "height": job.get("height"),
        "speakers": job.get("speakers"),
        "warnings": list(job.get("warnings") or []),
        "error": error,
        "metrics": job.get("metrics"),
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "original_url": f"{base}/original",
        "result_url": f"{base}/result" if done else None,
        "subtitles_vtt_url": f"{base}/subtitles.vtt" if done else None,
        "subtitles_srt_url": f"{base}/subtitles.srt" if done else None,
        "transcript_url": f"{base}/transcript" if done else None,
    }
