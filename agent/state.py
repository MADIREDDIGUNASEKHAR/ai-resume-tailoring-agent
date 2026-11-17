"""Graph state for the resume tailoring agent.

Values are kept JSON-friendly (dicts / primitives) so checkpoints serialize
cleanly and the API can return them directly. Pydantic models in
`agent.schemas` validate each value before it is written to state.
"""
from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    job: dict[str, Any]                       # models.Job.model_dump()
    original_resume_text: str
    job_analysis: dict[str, Any] | None       # schemas.JobRequirements
    tailored_resume: str | None
    match_score: int | None
    score_feedback: dict[str, Any] | None     # schemas.ScoreFeedback
    fabrication_report: dict[str, Any] | None  # schemas.FabricationReport
    revision_count: int
    # True once the single fabrication-driven revision has been used.
    fabrication_revision_done: bool
    # Best-scoring version so far (a revision that scores lower is undone).
    best_resume: str | None
    best_score: int | None
    best_feedback: dict[str, Any] | None
    approved: bool | None
    output_path: str | None
    email_status: str | None
    errors: list[str]


def initial_state(job: dict[str, Any], resume_text: str) -> AgentState:
    """A fully-populated starting state (every field reset, so re-runs on the
    same thread never inherit values from a previous run)."""
    return AgentState(
        job=job,
        original_resume_text=resume_text,
        job_analysis=None,
        tailored_resume=None,
        match_score=None,
        score_feedback=None,
        fabrication_report=None,
        revision_count=0,
        fabrication_revision_done=False,
        best_resume=None,
        best_score=None,
        best_feedback=None,
        approved=None,
        output_path=None,
        email_status=None,
        errors=[],
    )
