"""Request/response models for the HTTP API."""
from typing import Any, Literal

from pydantic import BaseModel, Field

RunStatusOut = Literal["running", "awaiting_approval", "completed", "rejected", "failed"]


class RunCreated(BaseModel):
    run_id: str
    status: RunStatusOut


class JobInfo(BaseModel):
    title: str
    company: str
    url: str = ""


class RunState(BaseModel):
    run_id: str
    status: RunStatusOut
    job: JobInfo | None = None
    job_analysis: dict[str, Any] | None = None
    match_score: int | None = None
    revision_count: int = 0
    score_feedback: dict[str, Any] | None = None
    fabrication_report: dict[str, Any] | None = None
    original_resume: str | None = None
    tailored_resume: str | None = None
    approved: bool | None = None
    email_status: str | None = None
    download_available: bool = False
    errors: list[str] = Field(default_factory=list)


class ApproveRequest(BaseModel):
    edited_resume: str | None = Field(default=None, max_length=50_000)


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
