# NextRoundAI API image (FastAPI + LangGraph agent)
#   docker build -t nextroundai-api .
#   docker run --env-file .env -p 8000:8000 nextroundai-api

# ── Build stage: install dependencies into a virtualenv ──────────────────────
FROM python:3.13-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt .
RUN pip install -r requirements.txt

# ── Runtime stage: code + venv, non-root user ────────────────────────────────
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PORT=8000
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Code stays root-owned (read-only for the app user); only output/ is writable.
COPY agent ./agent
COPY api ./api
COPY config ./config
COPY models ./models
COPY services ./services
COPY utils ./utils
COPY data ./data
COPY main.py ./
RUN mkdir -p /app/output && chown app:app /app/output
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=4)"
# PORT is set by platforms such as Render; defaults to 8000.
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT}"]
