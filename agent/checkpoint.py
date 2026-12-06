"""Checkpointer factory (swappable via the CHECKPOINTER setting)."""
import os
import sqlite3

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from config.settings import settings


def get_checkpointer(kind: str | None = None, db_path: str | None = None) -> BaseCheckpointSaver:
    """Return a checkpointer.

    - "sqlite" (default): durable local file, so paused runs survive restarts.
    - "postgres": DATABASE_URL; use where the local disk is ephemeral (e.g. Render).
    - "memory": in-process only (tests / throwaway runs).
    """
    kind = kind or settings.CHECKPOINTER
    if kind == "memory":
        return InMemorySaver()
    if kind == "postgres":
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        if not settings.DATABASE_URL:
            raise ValueError("CHECKPOINTER=postgres requires DATABASE_URL")
        # A pool, because the API runs graphs from several threads.
        pool = ConnectionPool(
            settings.DATABASE_URL,
            max_size=5,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            open=True,
        )
        saver = PostgresSaver(pool)  # type: ignore[arg-type]
        saver.setup()  # creates/migrates the checkpoint tables (idempotent)
        return saver
    if kind == "sqlite":
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = db_path or settings.CHECKPOINT_DB
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        return SqliteSaver(conn)
    raise ValueError(f"Unknown CHECKPOINTER '{kind}' (expected 'sqlite', 'postgres' or 'memory')")
