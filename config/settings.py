"""
Centralized configuration loader.

All settings are pulled from environment variables (and `.env` if present) and
validated by pydantic-settings. Attribute names are kept identical to the
original Settings class so existing services keep working unchanged.
"""
import os
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.path.join(_BASE_DIR, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── LLM (Groq) ────────────────────────────────────────────────────────────
    GROQ_API_KEY: str = ""
    # llama3-70b-8192 and llama-3.3-70b-versatile are both deprecated on Groq's
    # free/dev tiers; gpt-oss-120b is Groq's recommended replacement and supports
    # strict JSON-schema structured output. Override via env if needed.
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    # How ChatGroq produces structured output. "json_schema" needs a model with
    # structured-output support; use "function_calling" for Llama models.
    GROQ_STRUCTURED_METHOD: Literal["json_schema", "function_calling", "json_mode"] = "json_schema"
    GROQ_TEMPERATURE: float = 0.3
    GROQ_TIMEOUT_SECONDS: float = 120.0
    LLM_MAX_ATTEMPTS: int = 3
    # Groq free tier has low tokens-per-minute limits; on 429 we wait as long as
    # the API asks, up to this many times per call.
    RATE_LIMIT_MAX_WAITS: int = 6
    # Only applied to reasoning models (gpt-oss): low | medium | high | "" (unset)
    GROQ_REASONING_EFFORT: str = "low"

    # ── Agent behaviour ───────────────────────────────────────────────────────
    MATCH_THRESHOLD: int = 75
    MAX_REVISIONS: int = 2
    # Safety default: never actually send email unless explicitly disabled.
    DRY_RUN: bool = True

    # ── Checkpointing ─────────────────────────────────────────────────────────
    CHECKPOINTER: Literal["sqlite", "postgres", "memory"] = "sqlite"
    CHECKPOINT_DB: str = os.path.join(_BASE_DIR, "output", "checkpoints.sqlite")
    DATABASE_URL: str = ""  # used when CHECKPOINTER=postgres

    # ── API ───────────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:5173"  # comma-separated
    MAX_UPLOAD_MB: float = 2.0
    API_MAX_CONCURRENT_RUNS: int = 2

    # ── Email ─────────────────────────────────────────────────────────────────
    EMAIL_USER: str = ""
    EMAIL_PASSWORD: str = ""
    SMTP_SERVER: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    RECEIVER_EMAIL: str = ""
    SENDER_NAME: str = "Candidate"

    # ── Paths ─────────────────────────────────────────────────────────────────
    BASE_DIR: str = _BASE_DIR
    DATA_DIR: str = os.path.join(_BASE_DIR, "data")
    OUTPUT_DIR: str = os.path.join(_BASE_DIR, "output", "resumes")
    OUTBOX_DIR: str = os.path.join(_BASE_DIR, "output", "outbox")
    UPLOAD_DIR: str = os.path.join(_BASE_DIR, "output", "uploads")

    EXCEL_FILE: str = os.path.join(_BASE_DIR, "data", "option2_job_links.xlsx")
    JSON_FILE: str = os.path.join(_BASE_DIR, "data", "option2_jobs.json")
    RESUME_FILE: str = os.path.join(_BASE_DIR, "data", "candidate_resume.docx")

    def validate_runtime(self) -> list[str]:
        """Return a list of missing/invalid settings required for a real run."""
        errors: list[str] = []
        if not self.GROQ_API_KEY:
            errors.append("Missing environment variable: GROQ_API_KEY")
        if not self.DRY_RUN:
            # Email credentials are only needed when we may actually send.
            for key in ("EMAIL_USER", "EMAIL_PASSWORD", "RECEIVER_EMAIL"):
                if not getattr(self, key):
                    errors.append(f"Missing environment variable: {key} (required when DRY_RUN=false)")
        if not 0 <= self.MATCH_THRESHOLD <= 100:
            errors.append("MATCH_THRESHOLD must be between 0 and 100")
        if self.MAX_REVISIONS < 0:
            errors.append("MAX_REVISIONS must be >= 0")
        return errors


settings = Settings()
