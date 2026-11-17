"""
main.py
-------
CLI runner for NextRoundAI (LangGraph resume tailoring agent).

For each job (independently):
  analyze -> tailor -> score -> (revise loop) -> fabrication check
  -> PAUSE for human approval in the terminal -> save DOCX -> send email
     (DRY_RUN=true by default: the email is saved as an .eml draft, not sent).

Each job runs on its own checkpointed thread (thread_id = job id). Choosing
[s]kip leaves a job paused at the approval step; the next `python main.py`
resumes it from the checkpoint instead of starting over.
"""
import sys
import textwrap
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel

from agent.graph import build_graph, pending_interrupt, run_status, thread_config
from agent.schemas import ApprovalDecision
from agent.state import initial_state
from config.settings import settings
from models.job_model import Job
from services.document_service import read_resume
from services.parser_service import parse_jobs
from utils.logger import get_logger

logger = get_logger("main")


class JobResult(BaseModel):
    job: Job
    status: str = "not_started"
    match_score: int | None = None
    revision_count: int = 0
    resume_path: str | None = None
    email_status: str | None = None
    error: str = ""


# ── Terminal approval prompt ─────────────────────────────────────────────────


def _print_review(payload: dict[str, Any]) -> None:
    job = payload.get("job", {})
    feedback = payload.get("score_feedback") or {}
    report = payload.get("fabrication_report") or {}
    bar = "─" * 70
    print(f"\n{bar}\nREVIEW: Job {job.get('id')} | {job.get('title')} @ {job.get('company')}")
    print(bar)
    print(f"Match score     : {payload.get('match_score')}/100  (revisions: {payload.get('revision_count')})")
    print(f"Missing keywords: {', '.join(feedback.get('missing_keywords', [])) or '-'}")
    if report.get("passed"):
        print("Fabrication     : ✓ passed (nothing unsupported found)")
    else:
        flagged = {k: v for k, v in report.items() if isinstance(v, list) and v}
        print("Fabrication     : ⚠ FLAGGED — items not found in the original resume:")
        for key, items in flagged.items():
            print(f"                  {key}: {', '.join(items)}")
    preview = (payload.get("tailored_resume") or "").splitlines()[:15]
    print(f"{bar}\n" + "\n".join(preview) + ("\n…" if len(preview) == 15 else ""))
    print(bar)


def prompt_for_decision(payload: dict[str, Any]) -> ApprovalDecision | None:
    """Ask the reviewer. Returns None to leave the run paused (skip).
    Non-interactive input (EOF) is treated as skip — never as approval."""
    _print_review(payload)
    while True:
        try:
            choice = input(
                "[a]pprove & send   [r]eject   [v]iew full resume   [s]kip (keep paused) > "
            ).strip().lower()
        except EOFError:
            print("\nNo interactive input available; leaving job paused.")
            return None
        if choice in {"a", "approve"}:
            return ApprovalDecision(approved=True)
        if choice in {"r", "reject"}:
            try:
                reason = input("Reason (optional) > ").strip() or None
            except EOFError:
                reason = None
            return ApprovalDecision(approved=False, reason=reason)
        if choice in {"v", "view"}:
            print("\n" + textwrap.indent(payload.get("tailored_resume") or "", "  ") + "\n")
            continue
        if choice in {"s", "skip"}:
            return None
        print("Please enter a, r, v or s.")


# ── Per-job processing ───────────────────────────────────────────────────────


def process_job(graph: CompiledStateGraph, job: Job, resume_text: str) -> JobResult:
    """Run (or resume) one job through the graph. Never raises."""
    result = JobResult(job=job)
    thread_id = str(job.id)
    config = thread_config(thread_id)
    try:
        if pending_interrupt(graph, thread_id) is not None:
            logger.info(f"[Job {job.id}] Resuming run paused at human approval (checkpoint).")
        else:
            graph.invoke(initial_state(job.model_dump(), resume_text), config)

        while (payload := pending_interrupt(graph, thread_id)) is not None:
            decision = prompt_for_decision(payload)
            if decision is None:
                logger.info(f"[Job {job.id}] Left paused; re-run main.py to resume.")
                break
            graph.invoke(Command(resume=decision.model_dump()), config)

        values = graph.get_state(config).values
        result.status = run_status(graph, thread_id)
        result.match_score = values.get("match_score")
        result.revision_count = values.get("revision_count", 0)
        result.resume_path = values.get("output_path")
        result.email_status = values.get("email_status")
        result.error = "; ".join(values.get("errors") or [])
    except Exception as exc:  # noqa: BLE001 - isolate each job
        result.status = "failed"
        result.error = f"Unexpected error: {exc}"
        logger.error(f"[Job {job.id}] {result.error}", exc_info=True)
    return result


def print_summary(results: list[JobResult]) -> None:
    border = "═" * 60
    logger.info(border)
    logger.info(f"FINAL SUMMARY  (DRY_RUN={settings.DRY_RUN})")
    logger.info(border)
    for r in results:
        score = f"{r.match_score}" if r.match_score is not None else "-"
        logger.info(
            f"  {r.status.upper():<17} | Job {r.job.id:>3} | score {score:>3} | "
            f"revisions {r.revision_count} | {r.job.title} @ {r.job.company}"
        )
        if r.resume_path:
            logger.info(f"{'':20}→ resume: {r.resume_path}")
        if r.email_status:
            logger.info(f"{'':20}→ email : {r.email_status}")
        if r.error:
            logger.info(f"{'':20}✗ {r.error}")
    logger.info(border)


def _force_utf8_console() -> None:
    """Windows consoles/redirects default to a legacy codepage that cannot print
    box-drawing characters; switch stdout/stderr to UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    """Returns 0 if no job failed, 1 otherwise."""
    _force_utf8_console()
    logger.info("═" * 60)
    logger.info(f"NextRoundAI – starting (model={settings.GROQ_MODEL}, DRY_RUN={settings.DRY_RUN})")
    logger.info("═" * 60)

    errors = settings.validate_runtime()
    if errors:
        for e in errors:
            logger.critical(e)
        logger.critical("Aborting: fix the issues above and re-run.")
        return 1

    try:
        jobs = parse_jobs()
        resume_text = read_resume()
    except Exception as exc:
        logger.critical(f"Failed to load inputs: {exc}", exc_info=True)
        return 1

    graph = build_graph()
    logger.info(f"Processing {len(jobs)} job(s) …")
    results: list[JobResult] = []
    for job in jobs:
        logger.info("─" * 50)
        logger.info(f"Processing job {job.id}: {job.title} @ {job.company}")
        results.append(process_job(graph, job, resume_text))

    print_summary(results)
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
