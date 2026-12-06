"""API tests: FastAPI TestClient + scripted fake LLM + in-memory checkpointer."""
import io
import time

import pytest
from docx import Document
from fastapi.testclient import TestClient
from helpers import FABRICATED, ORIGINAL, FakeLLM, make_blank_pdf, make_text_pdf
from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import build_graph
from agent.nodes import AgentConfig
from api.main import create_app
from config.settings import settings

JOB_DESCRIPTION = "We need a backend engineer to build APIs with Python, Docker and PostgreSQL."


def make_docx(text: str = ORIGINAL) -> bytes:
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture
def client_factory(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "OUTPUT_DIR", str(tmp_path / "resumes"))
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))

    def factory(resumes: list[str] | None = None) -> TestClient:
        graph = build_graph(
            llm=FakeLLM(resumes or [ORIGINAL]),
            checkpointer=InMemorySaver(),
            config=AgentConfig(dry_run=True, outbox_dir=str(tmp_path / "outbox")),
        )
        return TestClient(create_app(graph))

    return factory


@pytest.fixture
def client(client_factory):
    return client_factory()


def post_run(client, data=None, docx: bytes | None = None, filename="resume.docx"):
    files = {"resume": (filename, docx if docx is not None else make_docx(), "application/octet-stream")}
    data = {"job_description": JOB_DESCRIPTION} if data is None else data
    return client.post("/runs", data=data, files=files)


def wait_until_settled(client, run_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/runs/{run_id}").json()
        if body["status"] != "running":
            return body
        time.sleep(0.05)
    raise AssertionError("run did not settle in time")


def start_and_wait(client, **kwargs) -> dict:
    response = post_run(client, **kwargs)
    assert response.status_code == 202, response.text
    return wait_until_settled(client, response.json()["run_id"])


def assert_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]


# ── Health and run creation ──────────────────────────────────────────────────


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert "dry_run" in body and "model" in body
    assert "api_key" not in str(body).lower()


def test_create_run_with_description_pauses_for_approval(client):
    state = start_and_wait(client, data={"job_description": JOB_DESCRIPTION, "job_title": "Backend Engineer", "company": "Initech"})

    assert state["status"] == "awaiting_approval"
    assert state["job"]["title"] == "Backend Engineer"
    assert state["match_score"] == 100
    assert state["fabrication_report"]["passed"] is True
    assert state["original_resume"].startswith("Jane Doe")
    assert state["tailored_resume"]
    assert state["download_available"] is False


def test_create_run_with_job_id(client):
    state = start_and_wait(client, data={"job_id": "1"})
    assert state["job"]["title"] == "Backend Software Engineer"


def test_fabrication_report_is_exposed(client_factory):
    state = start_and_wait(client_factory([FABRICATED]))
    assert state["status"] == "awaiting_approval"
    assert state["fabrication_report"]["passed"] is False


# ── Validation and limits ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "data",
    [{}, {"job_description": JOB_DESCRIPTION, "job_id": "1"}, {"job_description": "too short"}],
)
def test_job_input_validation(client, data):
    assert_error(post_run(client, data=data), 422, "validation_error")


def test_unknown_job_id(client):
    assert_error(post_run(client, data={"job_id": "999"}), 404, "job_not_found")


def test_rejects_unsupported_extension(client):
    assert_error(post_run(client, filename="resume.txt"), 415, "unsupported_file_type")


def test_create_run_with_pdf(client):
    state = start_and_wait(client, docx=make_text_pdf(ORIGINAL), filename="resume.pdf")
    assert state["status"] == "awaiting_approval"
    assert state["original_resume"].startswith("Jane Doe")


@pytest.mark.parametrize("payload", [make_text_pdf(ORIGINAL)[:200], b"PK not a pdf"])
def test_rejects_invalid_pdf(client, payload):
    assert_error(post_run(client, docx=payload, filename="resume.pdf"), 400, "invalid_pdf")


def test_rejects_scanned_pdf(client):
    response = post_run(client, docx=make_blank_pdf(), filename="scan.pdf")
    assert_error(response, 400, "resume_too_short")
    assert "Scanned" in response.json()["error"]["message"]


def test_rejects_large_file(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 0.001)
    assert_error(post_run(client), 413, "file_too_large")


@pytest.mark.parametrize("payload", [b"not a zip", b"PK\x03\x04 broken zip"])
def test_rejects_invalid_docx(client, payload):
    assert_error(post_run(client, docx=payload), 400, "invalid_docx")


def test_missing_file_is_validation_error(client):
    assert_error(client.post("/runs", data={"job_description": JOB_DESCRIPTION}), 422, "validation_error")


def test_unknown_run_is_404(client):
    assert_error(client.get("/runs/" + "0" * 32), 404, "run_not_found")
    assert_error(client.get("/runs/not-a-run-id"), 404, "run_not_found")


# ── Approve / reject / download ──────────────────────────────────────────────


def test_approve_then_download(client):
    run_id = start_and_wait(client)["run_id"]
    state = client.post(f"/runs/{run_id}/approve").json()

    assert state["status"] == "completed"
    assert state["download_available"] is True
    assert state["email_status"].startswith("dry_run")

    download = client.get(f"/runs/{run_id}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"PK")
    assert "attachment" in download.headers["content-disposition"]


def test_approve_with_edited_text(client):
    run_id = start_and_wait(client)["run_id"]
    edited = ORIGINAL.replace("Backend engineer", "Pragmatic backend engineer")
    state = client.post(f"/runs/{run_id}/approve", json={"edited_resume": edited}).json()
    assert state["tailored_resume"] == edited.strip()


def test_approve_twice_conflicts(client):
    run_id = start_and_wait(client)["run_id"]
    assert client.post(f"/runs/{run_id}/approve").status_code == 200
    assert_error(client.post(f"/runs/{run_id}/approve"), 409, "not_awaiting_approval")


def test_reject(client):
    run_id = start_and_wait(client)["run_id"]
    state = client.post(f"/runs/{run_id}/reject", json={"reason": "not a fit"}).json()

    assert state["status"] == "rejected"
    assert "not a fit" in state["email_status"]
    assert_error(client.get(f"/runs/{run_id}/download"), 409, "not_available")


def test_download_before_approval_conflicts(client):
    run_id = start_and_wait(client)["run_id"]
    assert_error(client.get(f"/runs/{run_id}/download"), 409, "not_available")


# ── SSE progress ─────────────────────────────────────────────────────────────


def _sse_events(client, run_id: str) -> list[str]:
    with client.stream("GET", f"/runs/{run_id}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        return [line[len("data: "):] for line in response.iter_lines() if line.startswith("data: ")]


def test_events_stream_node_progress(client):
    import json

    run_id = start_and_wait(client)["run_id"]
    events = [json.loads(e) for e in _sse_events(client, run_id)]

    nodes = [e["node"] for e in events if e["type"] == "node"]
    assert nodes == ["analyze_job", "tailor_resume", "score_match", "fabrication_check"]
    assert any(e["type"] == "awaiting_approval" for e in events)
    assert events[-1] == {"seq": events[-1]["seq"], "type": "status", "status": "awaiting_approval"}

    # After approval, a new connection replays only the latest segment.
    client.post(f"/runs/{run_id}/approve")
    events = [json.loads(e) for e in _sse_events(client, run_id)]
    assert [e.get("node") for e in events if e["type"] == "node"] == ["human_approval", "save_docx", "send_email"]
    assert events[-1]["status"] == "completed"
