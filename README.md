# NextRoundAI: Agentic Resume Tailoring System

A LangGraph agent that analyzes a job description, tailors a resume to it, scores its own output and revises until the match is good enough. A deterministic check flags anything the original resume doesn't support, and nothing is saved or emailed until a person approves it.

**Stack:** Python · LangGraph · LangChain · Groq (`gpt-oss-120b`) · FastAPI · React · TypeScript · SQLite / PostgreSQL · Docker

## Features

- **Bounded revision loop:** revises until the score reaches `MATCH_THRESHOLD` or `MAX_REVISIONS` is used up.
- **Fabrication guardrail:** flags employers, degrees, certifications, dates and skills missing from the original resume, including skills moved into jobs or projects that never used them.
- **Human approval:** the run pauses at a LangGraph interrupt. You can approve, edit or reject the result.
- **Resumable runs:** state is checkpointed in SQLite or PostgreSQL.
- **Review UI:** live progress over Server-Sent Events and a side-by-side diff.
- **Safe by default:** with `DRY_RUN=true`, emails are written as `.eml` drafts and never sent.

## How it works

```mermaid
flowchart TD
    A[analyze_job] --> B[tailor_resume] --> C[score_match]
    C -->|below threshold, revisions left| D[revise_resume]
    D --> C
    C -->|threshold met or limit reached| E[fabrication_check]
    E -->|flagged, first time| D
    E -->|passed, or already revised once| F{human_approval}
    F -->|approved| G[save_docx] --> H[send_email]
    F -->|rejected| I([End])
```

If the resume is still flagged after its one fabrication revision, the reviewer sees the report and decides.

## Quick start (Docker)

You need Docker with Compose and a [Groq API key](https://console.groq.com).

```bash
git clone https://github.com/MADIREDDIGUNASEKHAR/ai-resume-tailoring-agent.git
cd ai-resume-tailoring-agent
cp .env.example .env      # then set GROQ_API_KEY
docker compose up --build
```

- UI: http://localhost:5173
- API docs: http://localhost:8000/docs

To store checkpoints in PostgreSQL instead of SQLite:

```bash
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build
```

## Local development

**API** (CI runs on Python 3.13)

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env           # then set GROQ_API_KEY
uvicorn api.main:app --reload
```

**UI**

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

**Command line:** `python main.py` processes the sample jobs in `data/` and asks for approval in the terminal. A skipped job stays paused and resumes on the next run.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/runs` | Upload a resume (`.docx` or `.pdf`) with a job description or job ID |
| `GET` | `/runs/{run_id}` | Current state |
| `GET` | `/runs/{run_id}/events` | Progress stream (SSE) |
| `POST` | `/runs/{run_id}/approve` | Approve, optionally with an edited resume |
| `POST` | `/runs/{run_id}/reject` | Reject |
| `GET` | `/runs/{run_id}/download` | Tailored DOCX, after approval |
| `GET` | `/health` | Health check |

## Configuration

The main settings are below. See [`.env.example`](.env.example) for the full list.

| Variable | Example value | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | (required) | Groq API key |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Model |
| `MATCH_THRESHOLD` | `75` | Score needed to stop revising |
| `MAX_REVISIONS` | `2` | Limit on score-driven revisions |
| `DRY_RUN` | `true` | Save email drafts instead of sending |
| `CHECKPOINTER` | `sqlite` | `sqlite`, `postgres` or `memory` |

Sending real email also needs the `EMAIL_*`, `SMTP_*` and `RECEIVER_EMAIL` settings. Gmail requires an [App Password](https://myaccount.google.com/apppasswords).

## Tests

```bash
ruff check .
pytest -q
```

The 62 tests use a fake LLM and an in-memory checkpointer, so they need no API key or network. GitHub Actions runs both commands on every push and pull request.

## Project layout

```
agent/      LangGraph graph, nodes, state, LLM client and guardrail tools
api/        FastAPI app and run manager
frontend/   React + TypeScript review UI
services/   Resume and job parsing, DOCX output, email
config/     Settings
data/       Sample jobs and resume
tests/      Pytest suite
main.py     Command-line runner
render.yaml Render deployment blueprint
```

## Limitations

- Scanned (image-only) PDFs are not supported.
- Uploads are limited to 2 MB by default (`MAX_UPLOAD_MB`).
