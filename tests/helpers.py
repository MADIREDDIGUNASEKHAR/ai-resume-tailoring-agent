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


def make_text_pdf(text: str) -> bytes:
    """A minimal valid one-page PDF with the given ASCII lines (Helvetica)."""
    escaped = [ln.replace("\\", "\\\\").replace("(", r"\(").replace(")", r"\)") for ln in text.splitlines()]
    content = "BT /F1 10 Tf 50 760 Td 14 TL " + " ".join(f"({ln}) Tj T*" for ln in escaped) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def make_blank_pdf() -> bytes:
    """A valid PDF with no text, like a scanned (image-only) resume."""
    import io

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
