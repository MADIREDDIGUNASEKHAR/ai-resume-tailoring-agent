"""Graph tests with a scripted fake LLM and an in-memory checkpointer (no network)."""
import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import agent.nodes as nodes_module
from agent.graph import build_graph, pending_interrupt, run_status, thread_config
from agent.nodes import AgentConfig
from agent.schemas import JobRequirements
from agent.state import initial_state
from config.settings import settings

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


@pytest.fixture(autouse=True)
def isolated_output(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "OUTPUT_DIR", str(tmp_path / "resumes"))
    return tmp_path


def make_graph(llm, tmp_path, dry_run=True, max_revisions=2):
    cfg = AgentConfig(
        match_threshold=75,
        max_revisions=max_revisions,
        dry_run=dry_run,
        outbox_dir=str(tmp_path / "outbox"),
    )
    return build_graph(llm=llm, checkpointer=InMemorySaver(), config=cfg)


def start(graph):
    graph.invoke(initial_state(JOB, ORIGINAL), thread_config(JOB["id"]))
    return graph.get_state(thread_config(JOB["id"])).values


def resume(graph, decision):
    graph.invoke(Command(resume=decision), thread_config(JOB["id"]))
    return graph.get_state(thread_config(JOB["id"])).values


def outbox_files(tmp_path):
    outbox = tmp_path / "outbox"
    return list(outbox.iterdir()) if outbox.exists() else []


# ── Loop behaviour ───────────────────────────────────────────────────────────


def test_passes_first_time(tmp_path):
    llm = FakeLLM([ORIGINAL])
    graph = make_graph(llm, tmp_path)
    state = start(graph)

    assert run_status(graph, JOB["id"]) == "awaiting_approval"
    assert state["match_score"] == 100
    assert state["revision_count"] == 0
    assert len(llm.text_prompts) == 1
    assert state["fabrication_report"]["passed"] is True


def test_needs_one_revision(tmp_path):
    llm = FakeLLM([WEAK, ORIGINAL])
    graph = make_graph(llm, tmp_path)
    state = start(graph)

    assert state["revision_count"] == 1
    assert state["match_score"] == 100
    assert "Docker" in llm.text_prompts[1]  # feedback names the missing keywords
    assert run_status(graph, JOB["id"]) == "awaiting_approval"


def test_hits_max_revisions(tmp_path):
    llm = FakeLLM([WEAK])  # never improves
    graph = make_graph(llm, tmp_path, max_revisions=2)
    state = start(graph)

    assert state["revision_count"] == 2
    assert state["match_score"] == 50
    assert len(llm.text_prompts) == 3  # tailor + 2 revisions, then stops
    assert pending_interrupt(graph, JOB["id"]) is not None


def test_lower_scoring_revision_is_reverted(tmp_path):
    worse = WEAK.replace("FastAPI", "a web framework")  # scores 25
    llm = FakeLLM([WEAK, worse])
    graph = make_graph(llm, tmp_path)
    state = start(graph)

    assert state["revision_count"] == 2
    assert state["match_score"] == 50
    assert state["tailored_resume"] == WEAK.strip()  # output is whitespace-trimmed


# ── Fabrication guardrail ────────────────────────────────────────────────────


def test_fabrication_detected_and_revised(tmp_path):
    llm = FakeLLM([FABRICATED, ORIGINAL])
    graph = make_graph(llm, tmp_path)
    state = start(graph)

    assert state["fabrication_revision_done"] is True
    assert state["fabrication_report"]["passed"] is True
    assert "Kubernetes" not in state["tailored_resume"]
    fix_prompt = llm.text_prompts[1]
    assert "Google" in fix_prompt and "kubernetes" in fix_prompt.lower()
    assert run_status(graph, JOB["id"]) == "awaiting_approval"


def test_fabrication_revision_happens_only_once(tmp_path):
    llm = FakeLLM([FABRICATED])  # keeps fabricating
    graph = make_graph(llm, tmp_path)
    state = start(graph)

    assert len(llm.text_prompts) == 2  # tailor + exactly one fabrication fix
    payload = pending_interrupt(graph, JOB["id"])
    assert payload is not None  # the human decides, and sees the report
    assert payload["fabrication_report"]["passed"] is False
    assert "Google" in state["fabrication_report"]["names"]


# ── Human-in-the-loop and email safety ───────────────────────────────────────


def test_human_rejects(tmp_path):
    graph = make_graph(FakeLLM([ORIGINAL]), tmp_path)
    start(graph)
    state = resume(graph, {"approved": False, "reason": "not a fit"})

    assert run_status(graph, JOB["id"]) == "rejected"
    assert state["approved"] is False
    assert state["output_path"] is None
    assert "rejected" in state["email_status"]
    assert outbox_files(tmp_path) == []


def test_dry_run_prevents_sending(tmp_path, monkeypatch):
    def fail_send(*args, **kwargs):
        raise AssertionError("SMTP send must not be called in DRY_RUN")

    monkeypatch.setattr(nodes_module, "send_application_email", fail_send)
    graph = make_graph(FakeLLM([ORIGINAL]), tmp_path, dry_run=True)
    start(graph)
    state = resume(graph, {"approved": True})

    assert run_status(graph, JOB["id"]) == "completed"
    assert os.path.exists(state["output_path"])
    assert state["email_status"].startswith("dry_run")
    drafts = outbox_files(tmp_path)
    assert len(drafts) == 1 and drafts[0].suffix == ".eml"


def test_sends_only_after_approval_when_dry_run_off(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(nodes_module, "send_application_email", lambda job, path: sent.append(path))
    graph = make_graph(FakeLLM([ORIGINAL]), tmp_path, dry_run=False)
    start(graph)

    assert sent == []  # paused: nothing sent before approval
    state = resume(graph, {"approved": True})
    assert sent == [state["output_path"]]
    assert state["email_status"] == "sent"


def test_edited_resume_is_used(tmp_path):
    graph = make_graph(FakeLLM([ORIGINAL]), tmp_path)
    start(graph)
    edited = ORIGINAL.replace("Backend engineer", "Pragmatic backend engineer")
    state = resume(graph, {"approved": True, "edited_resume": edited})

    assert state["tailored_resume"] == edited.strip()
    assert os.path.exists(state["output_path"])


def test_send_email_node_refuses_without_approval(tmp_path):
    cfg = AgentConfig(dry_run=False, outbox_dir=str(tmp_path / "outbox"))
    send_email = nodes_module.make_nodes(FakeLLM([ORIGINAL]), cfg)["send_email"]
    result = send_email({"job": JOB, "approved": None, "output_path": "x.docx", "errors": []})
    assert "Refusing to send" in result["errors"][0]


def test_email_service_refuses_when_dry_run(monkeypatch, tmp_path):
    from models.job_model import Job
    from services.email_service import send_application_email

    monkeypatch.setattr(settings, "DRY_RUN", True)
    with pytest.raises(RuntimeError, match="DRY_RUN"):
        send_application_email(Job(**JOB), str(tmp_path / "resume.docx"))


# ── Failure isolation ────────────────────────────────────────────────────────


def test_llm_failure_marks_run_failed(tmp_path):
    graph = make_graph(FakeLLM([ORIGINAL], fail=True), tmp_path)
    state = start(graph)

    assert run_status(graph, JOB["id"]) == "failed"
    assert state["errors"] and "analyze_job" in state["errors"][0]
    assert state["tailored_resume"] is None
