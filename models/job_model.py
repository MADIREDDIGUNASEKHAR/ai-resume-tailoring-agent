import re

from pydantic import BaseModel, Field


class Job(BaseModel):
    """Represents a single job posting with all relevant metadata."""

    id: int | str  # int for jobs from data/, the run id for API runs
    title: str
    company: str
    description: str
    url: str = ""
    requirements: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)

    def safe_filename_part(self) -> str:
        """Returns a filesystem-safe string combining title and company."""
        raw = f"{self.title}_{self.company}"
        sanitized = re.sub(r"[^\w\s-]", "", raw)
        sanitized = re.sub(r"[\s]+", "_", sanitized.strip())
        return sanitized[:80]  # cap length for OS path limits

    def full_description(self) -> str:
        """Description plus any structured requirement lists, for LLM analysis."""
        parts = [self.description.strip()]
        if self.requirements:
            parts.append("Requirements:\n" + "\n".join(f"- {r}" for r in self.requirements))
        if self.nice_to_have:
            parts.append("Nice to have:\n" + "\n".join(f"- {r}" for r in self.nice_to_have))
        return "\n\n".join(p for p in parts if p)

    def __repr__(self) -> str:
        return f"<Job id={self.id} title='{self.title}' company='{self.company}'>"
