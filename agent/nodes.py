"""Graph nodes. Each node takes the AgentState and returns a partial update.

Nodes wrap the existing services (document_service, email_service) and the
agent tools. Every node is guarded: an exception is recorded in `errors` and
the graph routes to END, so one job's failure never affects other jobs.
"""
import functools
import re
from collections.abc import Callable
from typing import Any

from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt
from pydantic import BaseModel

from agent.llm import LLMClient
from agent.schemas import ApprovalDecision, FabricationReport, JobRequirements, ScoreFeedback
from agent.state import AgentState
from agent.tools import (
    ats_keyword_score,
    contains_term,
    dedupe,
    extract_requirements,
    skill_gap_check,
)
from config.settings import settings
from models.job_model import Job
from services.document_service import save_resume
from services.email_service import save_email_draft, send_application_email
from utils.logger import get_logger

logger = get_logger(__name__)

NodeFn = Callable[[AgentState], dict[str, Any]]


class AgentConfig(BaseModel):
    """Runtime knobs for the graph (defaults come from settings / env)."""

    match_threshold: int = settings.MATCH_THRESHOLD
    max_revisions: int = settings.MAX_REVISIONS
    dry_run: bool = settings.DRY_RUN
    outbox_dir: str = settings.OUTBOX_DIR
    min_resume_chars: int = 200


# ══════════════════════════════════════════════════════════════════════════════
# Prompts
# ══════════════════════════════════════════════════════════════════════════════

_TRUTHFULNESS_RULES = """\
HARD RULES (violating any of these is unacceptable):
- Use ONLY facts present in the ORIGINAL RESUME.
- NEVER add employers, job titles, dates, degrees, schools, certifications, \
skills, tools, technologies, metrics or years of experience that are not in \
the original resume.
- You MAY reorder sections and bullets, rephrase, tighten wording, and \
emphasize experience that is relevant to the job.
- If the job asks for something the candidate does not have, leave it out. \
Do not imply it."""

_FORMAT_RULES = """\
OUTPUT FORMAT: plain text only (no markdown, no **bold**, no code fences, no commentary).
Line 1: candidate name. Line 2: contact details.
Then these section headings in UPPERCASE on their own line, each followed by its content:
SUMMARY, SKILLS, EXPERIENCE, PROJECTS, EDUCATION (plus CERTIFICATIONS only if the original has them).
Use "- " at the start of each bullet."""

_TAILOR_SYSTEM = (
    "You are an expert, scrupulously honest resume writer who tailors resumes for "
    "ATS systems without ever fabricating information.\n\n"
    + _TRUTHFULNESS_RULES
    + "\n\n"
    + _FORMAT_RULES
)


def _job_block(job: Job, analysis: JobRequirements | None) -> str:
    lines = [f"Title: {job.title}", f"Company: {job.company}", f"Description:\n{job.full_description()}"]
    if analysis:
        lines += [
            f"Seniority: {analysis.seniority}",
            f"Must-have skills: {', '.join(analysis.must_have_skills) or 'n/a'}",
            f"Nice-to-have skills: {', '.join(analysis.nice_to_have_skills) or 'n/a'}",
            f"ATS keywords: {', '.join(analysis.keywords) or 'n/a'}",
        ]
    return "\n".join(lines)


def clean_resume_text(text: str) -> str:
    """Strip markdown artefacts the DOCX writer would otherwise print literally."""
    text = re.sub(r"^```[a-zA-Z]*\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════


def guarded(name: str) -> Callable[[NodeFn], NodeFn]:
    """Record exceptions in state['errors'] instead of crashing the run.
    LangGraph control-flow exceptions (e.g. interrupt) are re-raised untouched."""

    def decorator(fn: NodeFn) -> NodeFn:
        @functools.wraps(fn)
        def wrapper(state: AgentState) -> dict[str, Any]:
            job_id = state.get("job", {}).get("id", "?")
            logger.info(f"[Job {job_id}] ▶ {name}")
            try:
                return fn(state)
            except GraphBubbleUp:
                raise
            except Exception as exc:  # noqa: BLE001 - deliberately broad: isolate failures
                logger.error(f"[Job {job_id}] {name} failed: {exc}", exc_info=True)
                return {"errors": [*state.get("errors", []), f"{name}: {exc}"]}

        return wrapper

    return decorator


def _analysis(state: AgentState) -> JobRequirements | None:
    raw = state.get("job_analysis")
    return JobRequirements.model_validate(raw) if raw else None


def scoring_keywords(analysis: JobRequirements | None) -> list[str]:
    if analysis is None:
        return []
    return dedupe([*analysis.must_have_skills, *analysis.keywords])


# ══════════════════════════════════════════════════════════════════════════════
# Node factory
# ══════════════════════════════════════════════════════════════════════════════


def make_nodes(llm: LLMClient, cfg: AgentConfig) -> dict[str, NodeFn]:
    """Build node callables bound to an LLM client and config."""

    def _generate(system: str, user: str) -> str:
        text = clean_resume_text(llm.text(system, user))
        if len(text) < cfg.min_resume_chars:
            raise ValueError(f"LLM returned a too-short resume ({len(text)} chars)")
        return text

    @guarded("analyze_job")
    def analyze_job(state: AgentState) -> dict[str, Any]:
        job = Job.model_validate(state["job"])
        analysis = extract_requirements(job.full_description(), llm)
        return {"job_analysis": analysis.model_dump()}

    @guarded("tailor_resume")
    def tailor_resume(state: AgentState) -> dict[str, Any]:
        job = Job.model_validate(state["job"])
        user = (
            f"ORIGINAL RESUME:\n{state['original_resume_text']}\n\n"
            f"TARGET JOB:\n{_job_block(job, _analysis(state))}\n\n"
            "Tailor the resume for this job."
        )
        return {"tailored_resume": _generate(_TAILOR_SYSTEM, user)}

    @guarded("score_match")
    def score_match(state: AgentState) -> dict[str, Any]:
        keywords = scoring_keywords(_analysis(state))
        ats = ats_keyword_score.invoke(
            {"resume_text": state.get("tailored_resume") or "", "keywords": keywords}
        )
        original = state["original_resume_text"]
        missing: list[str] = ats["missing_keywords"]
        actionable = [k for k in missing if contains_term(original, k)]
        unsupported = [k for k in missing if k not in actionable]
        summary = (
            f"ATS keyword coverage {ats['score']}/100 "
            f"({len(ats['matched_keywords'])}/{len(keywords)} keywords). "
            + (f"Surface these (present in original): {', '.join(actionable)}. " if actionable else "")
            + (f"Not in original, must NOT be added: {', '.join(unsupported)}." if unsupported else "")
        ).strip()
        feedback = ScoreFeedback(
            matched_keywords=ats["matched_keywords"],
            missing_keywords=missing,
            actionable_keywords=actionable,
            unsupported_keywords=unsupported,
            summary=summary,
        )
        job_id = state["job"].get("id")
        logger.info(f"[Job {job_id}] score={ats['score']} | {summary}")

        # Keep the best-scoring version: a revision that lowers the score is undone.
        best_score = state.get("best_score")
        if best_score is not None and ats["score"] < best_score and state.get("best_resume"):
            logger.info(f"[Job {job_id}] revision scored lower ({ats['score']} < {best_score}); reverting")
            return {
                "tailored_resume": state["best_resume"],
                "match_score": best_score,
                "score_feedback": state.get("best_feedback"),
            }
        return {
            "match_score": ats["score"],
            "score_feedback": feedback.model_dump(),
            "best_resume": state.get("tailored_resume"),
            "best_score": ats["score"],
            "best_feedback": feedback.model_dump(),
        }

    @guarded("revise_resume")
    def revise_resume(state: AgentState) -> dict[str, Any]:
        job = Job.model_validate(state["job"])
        report_raw = state.get("fabrication_report")
        report = FabricationReport.model_validate(report_raw) if report_raw else None
        fabrication_mode = (
            report is not None and not report.passed and not state.get("fabrication_revision_done")
        )
        feedback = state.get("score_feedback") or {}
        forbidden = dedupe(
            [*feedback.get("unsupported_keywords", []), *(report.all_items() if report else [])]
        )

        if fabrication_mode:
            instruction = (
                "The CURRENT TAILORED RESUME contains items NOT supported by the original "
                f"resume: {', '.join(report.all_items())}.\n"  # type: ignore[union-attr]
                "Remove or correct every one of them so that every fact matches the "
                "original resume exactly. Keep everything else."
            )
        else:
            instruction = (
                f"Feedback: {feedback.get('summary', '')}\n"
                + (
                    "Make these keywords (which ARE supported by the original resume) more "
                    f"visible: {', '.join(feedback.get('actionable_keywords', []))}.\n"
                    if feedback.get("actionable_keywords")
                    else ""
                )
                + (
                    "Keep every one of these keywords, which already appear: "
                    f"{', '.join(feedback.get('matched_keywords', []))}.\n"
                    if feedback.get("matched_keywords")
                    else ""
                )
                + "Improve relevance to the job by reordering and rephrasing only."
            )
        if forbidden:
            instruction += f"\nDo NOT mention any of these (unsupported): {', '.join(forbidden)}."

        user = (
            f"ORIGINAL RESUME (the only source of truth):\n{state['original_resume_text']}\n\n"
            f"TARGET JOB:\n{_job_block(job, _analysis(state))}\n\n"
            f"CURRENT TAILORED RESUME:\n{state.get('tailored_resume') or ''}\n\n"
            f"REVISION INSTRUCTIONS:\n{instruction}\n\n"
            "Return the full revised resume."
        )
        update: dict[str, Any] = {
            "tailored_resume": _generate(_TAILOR_SYSTEM, user),
            "revision_count": state.get("revision_count", 0) + 1,
        }
        if fabrication_mode:
            update["fabrication_revision_done"] = True
            # The cleaned version becomes the new baseline; never revert to a
            # higher-scoring version that contained fabricated items.
            update["best_resume"] = None
            update["best_score"] = None
            update["best_feedback"] = None
        return update

    @guarded("fabrication_check")
    def fabrication_check(state: AgentState) -> dict[str, Any]:
        report = skill_gap_check.invoke(
            {
                "original_resume": state["original_resume_text"],
                "tailored_resume": state.get("tailored_resume") or "",
            }
        )
        if not report["passed"]:
            logger.warning(f"[Job {state['job'].get('id')}] fabrication check flagged: {report}")
        return {"fabrication_report": report}

    @guarded("human_approval")
    def human_approval(state: AgentState) -> dict[str, Any]:
        job = state["job"]
        # Execution pauses here until resumed with Command(resume=<decision>).
        # (On resume the node re-runs from the top, so nothing above has side effects.)
        decision_raw = interrupt(
            {
                "type": "approval_request",
                "job": {k: job.get(k) for k in ("id", "title", "company", "url")},
                "match_score": state.get("match_score"),
                "score_feedback": state.get("score_feedback"),
                "fabrication_report": state.get("fabrication_report"),
                "revision_count": state.get("revision_count", 0),
                "tailored_resume": state.get("tailored_resume"),
            }
        )
        if isinstance(decision_raw, bool):
            decision = ApprovalDecision(approved=decision_raw)
        else:
            decision = ApprovalDecision.model_validate(decision_raw)

        update: dict[str, Any] = {"approved": decision.approved}
        if not decision.approved:
            update["email_status"] = "not_sent: rejected by reviewer" + (
                f" ({decision.reason})" if decision.reason else ""
            )
            logger.info(f"[Job {job.get('id')}] rejected by reviewer")
            return update

        if decision.edited_resume and decision.edited_resume.strip():
            edited = decision.edited_resume.strip()
            update["tailored_resume"] = edited
            # Re-check for the record; the human's edit is authoritative.
            update["fabrication_report"] = skill_gap_check.invoke(
                {"original_resume": state["original_resume_text"], "tailored_resume": edited}
            )
        logger.info(f"[Job {job.get('id')}] approved by reviewer")
        return update

    @guarded("save_docx")
    def save_docx(state: AgentState) -> dict[str, Any]:
        if state.get("approved") is not True:
            raise PermissionError("Refusing to save: resume not approved.")
        path = save_resume(state.get("tailored_resume") or "", Job.model_validate(state["job"]))
        return {"output_path": path}

    @guarded("send_email")
    def send_email(state: AgentState) -> dict[str, Any]:
        # Hard guard: never send without explicit human approval.
        if state.get("approved") is not True:
            raise PermissionError("Refusing to send email: no explicit human approval.")
        output_path = state.get("output_path")
        if not output_path:
            raise FileNotFoundError("No saved resume to attach.")
        job = Job.model_validate(state["job"])
        if cfg.dry_run:
            draft = save_email_draft(job, output_path, cfg.outbox_dir)
            return {"email_status": f"dry_run: not sent, draft saved to {draft}"}
        send_application_email(job, output_path)
        return {"email_status": "sent"}

    return {
        "analyze_job": analyze_job,
        "tailor_resume": tailor_resume,
        "score_match": score_match,
        "revise_resume": revise_resume,
        "fabrication_check": fabrication_check,
        "human_approval": human_approval,
        "save_docx": save_docx,
        "send_email": send_email,
    }
