"""Pydantic models used by the agent's tools, nodes and LLM structured output."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class JobRequirements(BaseModel):
    """Structured analysis of a job description (LLM structured output)."""

    # extra="forbid" -> additionalProperties: false, required by Groq strict mode.
    model_config = ConfigDict(extra="forbid")

    must_have_skills: list[str] = Field(
        description="Hard requirements: concrete skills/technologies, 1-3 words each."
    )
    nice_to_have_skills: list[str] = Field(
        description="Optional/bonus skills or technologies, 1-3 words each."
    )
    keywords: list[str] = Field(
        description="ATS keywords a recruiter would search for (skills, tools, "
        "methodologies), 1-3 words each, most important first."
    )
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"] = Field(
        description="Seniority level implied by the posting."
    )


class AtsScore(BaseModel):
    """Deterministic keyword-coverage score."""

    score: int = Field(ge=0, le=100)
    matched_keywords: list[str]
    missing_keywords: list[str]


class ScoreFeedback(BaseModel):
    """Feedback produced by the score_match node to steer revisions."""

    matched_keywords: list[str]
    missing_keywords: list[str]
    # Missing from the tailored resume but present in the original -> can be surfaced.
    actionable_keywords: list[str]
    # Missing from both -> must NOT be added (would be fabrication).
    unsupported_keywords: list[str]
    summary: str


class FabricationReport(BaseModel):
    """Items found in the tailored resume that do not appear in the original."""

    passed: bool
    skills: list[str] = Field(default_factory=list)
    names: list[str] = Field(
        default_factory=list,
        description="Proper nouns (employers, schools, products, certifying bodies).",
    )
    degrees: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list, description="Years / durations.")
    misattributed: list[str] = Field(
        default_factory=list,
        description="Skills placed under a job/project whose original entry never mentions them, "
        "as 'Skill → entry header'.",
    )

    def all_items(self) -> list[str]:
        return [
            *self.skills, *self.names, *self.degrees, *self.certifications, *self.dates,
            *self.misattributed,
        ]


class ApprovalDecision(BaseModel):
    """Value supplied by a human when resuming from the approval interrupt."""

    approved: bool
    edited_resume: str | None = None
    reason: str | None = None
