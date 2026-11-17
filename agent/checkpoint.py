"""Checkpointer factory (swappable via the CHECKPOINTER setting)."""
import os
import sqlite3

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from config.settings import settings


def get_checkpointer(kind: str | None = None, db_path: str | None = None) -> BaseCheckpointSaver:
    """Return a checkpointer.

    - "sqlite" (default): durable local file, so paused runs survive restarts.
    - "memory": in-process only (tests / throwaway runs).
    """
    kind = kind or settings.CHECKPOINTER
    if kind == "memory":
        return InMemorySaver()
    if kind == "sqlite":
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = db_path or settings.CHECKPOINT_DB
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        return SqliteSaver(conn)
    raise ValueError(f"Unknown CHECKPOINTER '{kind}' (expected 'sqlite' or 'memory')")
