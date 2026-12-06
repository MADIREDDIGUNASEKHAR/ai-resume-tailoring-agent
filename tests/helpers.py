"""Shared test fixtures: sample resumes, a job, and a scripted fake LLM."""
from agent.schemas import JobRequirements

ORIGINAL = """Jane Doe
jane@example.com | Springfield
SUMMARY
Backend engineer who builds REST APIs and data pipelines for internal teams.
SKILLS
Python, Docker, PostgreSQL, FastAPI
EXPERIENCE
Software Engineer | Acme Corp
2021 - 2023
- Built REST APIs with FastAPI and PostgreSQL serving internal dashboards
- Containerized services with Docker and maintained deployment scripts
EDUCATION
B.S. Computer Science, State University, 2020
"""
# Scores 50: drops Docker and PostgreSQL (2 of the 4 keywords).
WEAK = (
    ORIGINAL.replace("Docker, PostgreSQL, ", "")
    .replace(" and PostgreSQL", "")
    .replace("with Docker ", "")
)
# Scores 100 but invents a skill and an employer.
FABRICATED = ORIGINAL + "- Ran Kubernetes clusters at Google\n"

JOB = {
    "id": 7,
    "title": "Backend Engineer",
    "company": "Initech",
    "description": "Build APIs.",
    "url": "https://example.com/job/7",
    "requirements": [],
    "nice_to_have": [],
}


class FakeLLM:
    """Returns fixed requirements and a scripted sequence of resume texts."""

    def __init__(self, resumes: list[str], fail: bool = False) -> None:
        self.resumes = list(resumes)
        self.fail = fail
        self.text_prompts: list[str] = []

    def structured(self, schema, system, user):
        if self.fail:
            raise RuntimeError("LLM unavailable")
        return JobRequirements(
            must_have_skills=["Python", "Docker", "PostgreSQL", "FastAPI"],
            nice_to_have_skills=[],
            keywords=[],
            seniority="mid",
        )

    def text(self, system, user):
        self.text_prompts.append(user)
        # Repeat the last scripted resume if the graph asks for more.
        return self.resumes.pop(0) if len(self.resumes) > 1 else self.resumes[0]
