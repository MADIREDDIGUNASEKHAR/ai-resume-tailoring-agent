"""
NextRoundAI HTTP API.

    uvicorn api.main:app --reload

Endpoints
  POST /runs                    upload resume (.docx or .pdf) + job description (or job id) -> run_id
  GET  /runs/{run_id}           current state
  GET  /runs/{run_id}/events    SSE: node-by-node progress (closes when the run pauses or ends)
  POST /runs/{run_id}/approve   resume from the approval interrupt (optional edited resume)
  POST /runs/{run_id}/reject    resume from the approval interrupt with a rejection
  GET  /runs/{run_id}/download  tailored DOCX (after approval)
  GET  /health

All errors use one shape: {"error": {"code", "message", "details"}}.
"""
import asyncio
import json
import os
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from langgraph.graph.state import CompiledStateGraph
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent.graph import build_graph
from agent.state import initial_state
from api.runs import RunManager
from api.schemas import ApproveRequest, ErrorResponse, JobInfo, RejectRequest, RunCreated, RunState
from config.settings import settings
from models.job_model import Job
from services.document_service import read_resume
from services.parser_service import parse_jobs
from utils.helpers import ensure_dir
from utils.logger import get_logger

logger = get_logger(__name__)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_ALLOWED_UPLOAD_TYPES = {DOCX_MIME, "application/pdf", "application/octet-stream", ""}
# extension -> (file signature, error code). DOCX files are zip archives.
_UPLOAD_KINDS = {".docx": (b"PK", "invalid_docx"), ".pdf": (b"%PDF", "invalid_pdf")}
_RUN_ID = re.compile(r"^[0-9a-f]{32}$")
_MIN_JD_CHARS, _MAX_JD_CHARS = 50, 20_000
_TERMINAL = {"awaiting_approval", "completed", "rejected", "failed"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        self.status, self.code, self.message, self.details = status, code, message, details


def _error(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details}}
    return JSONResponse(status_code=status, content=jsonable_encoder(body))


def create_app(graph: CompiledStateGraph | None = None) -> FastAPI:
    manager = RunManager(graph or build_graph(), max_workers=settings.API_MAX_CONCURRENT_RUNS)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        manager.shutdown()

    app = FastAPI(
        title="NextRoundAI API",
        version="0.3.0",
        lifespan=lifespan,
        responses={code: {"model": ErrorResponse} for code in (400, 404, 409, 413, 415, 422, 500)},
    )
    app.state.manager = manager
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    # ── Consistent error responses ───────────────────────────────────────────

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(422, "validation_error", "Request validation failed.", exc.errors())

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.error(f"Unhandled API error: {exc}", exc_info=True)
        return _error(500, "internal_error", "Internal server error.")

    # ── Helpers ──────────────────────────────────────────────────────────────

    def require_run(run_id: str) -> str:
        if not _RUN_ID.match(run_id) or manager.status(run_id) == "not_found":
            raise ApiError(404, "run_not_found", f"Run '{run_id}' not found.")
        return run_id

    def run_state(run_id: str) -> RunState:
        values = manager.values(run_id)
        job = values.get("job")
        output_path = values.get("output_path")
        return RunState(
            run_id=run_id,
            status=manager.status(run_id),  # type: ignore[arg-type]
            job=JobInfo(**{k: job.get(k, "") for k in ("title", "company", "url")}) if job else None,
            job_analysis=values.get("job_analysis"),
            match_score=values.get("match_score"),
            revision_count=values.get("revision_count", 0),
            score_feedback=values.get("score_feedback"),
            fabrication_report=values.get("fabrication_report"),
            original_resume=values.get("original_resume_text"),
            tailored_resume=values.get("tailored_resume"),
            approved=values.get("approved"),
            email_status=values.get("email_status"),
            download_available=bool(output_path and os.path.exists(output_path)),
            errors=manager.errors(run_id),
        )

    async def read_upload(resume: UploadFile, run_id: str) -> str:
        ext = os.path.splitext((resume.filename or "").lower())[1]
        if ext not in _UPLOAD_KINDS or (resume.content_type or "") not in _ALLOWED_UPLOAD_TYPES:
            raise ApiError(415, "unsupported_file_type", "Resume must be a .docx or .pdf file.")
        signature, code = _UPLOAD_KINDS[ext]
        max_bytes = int(settings.MAX_UPLOAD_MB * 1024 * 1024)
        data = await resume.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ApiError(413, "file_too_large", f"Resume must be at most {settings.MAX_UPLOAD_MB} MB.")
        if not data.startswith(signature):
            raise ApiError(400, code, f"File is not a valid {ext} document.")
        path = os.path.join(ensure_dir(settings.UPLOAD_DIR), f"{run_id}{ext}")
        with open(path, "wb") as fh:
            fh.write(data)
        try:
            text = await run_in_threadpool(read_resume, path)
        except Exception as exc:  # noqa: BLE001 - python-docx/pypdf raise various errors
            raise ApiError(400, code, f"Could not read the {ext} document.") from exc
        if len(text.strip()) < 100:
            hint = " Scanned (image-only) PDFs are not supported." if ext == ".pdf" else ""
            raise ApiError(400, "resume_too_short", "Resume has too little text to tailor." + hint)
        return text

    def resolve_job(run_id: str, job_description: str | None, job_id: int | None,
                    job_title: str, company: str) -> Job:
        if (job_description is None) == (job_id is None):
            raise ApiError(422, "validation_error", "Provide exactly one of job_description or job_id.")
        if job_id is not None:
            match = next((j for j in parse_jobs() if j.id == job_id), None)
            if match is None:
                raise ApiError(404, "job_not_found", f"Job id {job_id} not found in data/.")
            return match.model_copy(update={"id": run_id})
        description = (job_description or "").strip()
        if not _MIN_JD_CHARS <= len(description) <= _MAX_JD_CHARS:
            raise ApiError(
                422, "validation_error",
                f"job_description must be {_MIN_JD_CHARS}-{_MAX_JD_CHARS} characters.",
            )
        return Job(id=run_id, title=job_title.strip(), company=company.strip(), description=description)

    # ── Routes ───────────────────────────────────────────────────────────────

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": settings.GROQ_MODEL,
            "llm_configured": bool(settings.GROQ_API_KEY),
            "dry_run": settings.DRY_RUN,
        }

    @app.post("/runs", status_code=202, response_model=RunCreated)
    async def create_run(
        resume: UploadFile = File(..., description="Resume as .docx or .pdf"),
        job_description: str | None = Form(None),
        job_id: int | None = Form(None),
        job_title: str = Form("Target Role", min_length=1, max_length=200),
        company: str = Form("Target Company", min_length=1, max_length=200),
    ) -> RunCreated:
        run_id = uuid.uuid4().hex
        job = resolve_job(run_id, job_description, job_id, job_title, company)
        resume_text = await read_upload(resume, run_id)
        manager.start(run_id, initial_state(job.model_dump(), resume_text))
        logger.info(f"[run {run_id}] started for '{job.title}' @ '{job.company}'")
        return RunCreated(run_id=run_id, status="running")

    @app.get("/runs/{run_id}", response_model=RunState)
    def get_run(run_id: str) -> RunState:
        return run_state(require_run(run_id))

    @app.post("/runs/{run_id}/approve", response_model=RunState)
    async def approve_run(run_id: str, body: ApproveRequest | None = Body(None)) -> RunState:
        require_run(run_id)
        decision = {"approved": True, "edited_resume": body.edited_resume if body else None}
        if not await run_in_threadpool(manager.resume, run_id, decision):
            raise ApiError(409, "not_awaiting_approval", f"Run is '{manager.status(run_id)}', not awaiting approval.")
        return run_state(run_id)

    @app.post("/runs/{run_id}/reject", response_model=RunState)
    async def reject_run(run_id: str, body: RejectRequest | None = Body(None)) -> RunState:
        require_run(run_id)
        decision = {"approved": False, "reason": body.reason if body else None}
        if not await run_in_threadpool(manager.resume, run_id, decision):
            raise ApiError(409, "not_awaiting_approval", f"Run is '{manager.status(run_id)}', not awaiting approval.")
        return run_state(run_id)

    @app.get("/runs/{run_id}/download", response_class=FileResponse)
    def download(run_id: str) -> FileResponse:
        require_run(run_id)
        path = manager.values(run_id).get("output_path")
        if not path or not os.path.exists(path):
            raise ApiError(409, "not_available", f"No DOCX yet: run is '{manager.status(run_id)}'.")
        return FileResponse(path, media_type=DOCX_MIME, filename=os.path.basename(path))

    @app.get("/runs/{run_id}/events")
    async def events(run_id: str) -> StreamingResponse:
        require_run(run_id)

        async def stream() -> AsyncIterator[str]:
            # Replay only the current segment (since the run last paused), so a
            # client never sees a stale "awaiting_approval" status after approving.
            history = manager.events(run_id)
            statuses = [i for i, e in enumerate(history) if e["type"] == "status"]
            if not manager.is_active(run_id) and statuses:
                statuses = statuses[:-1]  # include the final segment and its status
            sent, idle = (statuses[-1] + 1 if statuses else 0), 0.0
            while True:
                history = manager.events(run_id)
                while sent < len(history):
                    event = history[sent]
                    sent += 1
                    yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    idle = 0.0
                if not manager.is_active(run_id):
                    # Paused or finished: send the final status (unless just sent) and close.
                    if not history or history[-1]["type"] != "status":
                        status = {"type": "status", "status": manager.status(run_id)}
                        yield f"event: status\ndata: {json.dumps(status)}\n\n"
                    return
                await asyncio.sleep(0.5)
                idle += 0.5
                if idle >= 15:  # keep proxies from closing an idle connection
                    yield ": keepalive\n\n"
                    idle = 0.0

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
