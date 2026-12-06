"""Runs the graph in background threads and records node-by-node progress events.

Graph state lives in the checkpointer (thread_id = run_id), so a run paused at
human approval survives an API restart. Progress events are kept in memory
only: they exist for live SSE streaming, not as a history.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from agent.graph import run_status, thread_config
from agent.state import AgentState
from utils.logger import get_logger

logger = get_logger(__name__)

# Per-node fields that are small enough to include in a progress event.
_EVENT_FIELDS = ("match_score", "revision_count", "approved", "email_status")


class RunManager:
    def __init__(self, graph: CompiledStateGraph, max_workers: int = 2) -> None:
        self.graph = graph
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="run")
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._active: set[str] = set()
        self._crashes: dict[str, str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ── Queries ──────────────────────────────────────────────────────────────

    def values(self, run_id: str) -> AgentState:
        return self.graph.get_state(thread_config(run_id)).values or {}  # type: ignore[return-value]

    def status(self, run_id: str) -> str:
        """running | awaiting_approval | completed | rejected | failed | not_found"""
        if run_id in self._crashes:
            return "failed"
        status = run_status(self.graph, run_id)
        if status == "not_started":
            return "running" if run_id in self._active else "not_found"
        if status == "running" and run_id not in self._active:
            return "failed"  # stopped mid-run, e.g. the server restarted
        return status

    def errors(self, run_id: str) -> list[str]:
        errors = list(self.values(run_id).get("errors") or [])
        if run_id in self._crashes:
            errors.append(self._crashes[run_id])
        elif self.status(run_id) == "failed" and not errors:
            errors.append("Run was interrupted before finishing (server restart?).")
        return errors

    def is_active(self, run_id: str) -> bool:
        return run_id in self._active

    def events(self, run_id: str) -> list[dict[str, Any]]:
        return self._events.get(run_id, [])

    # ── Commands ─────────────────────────────────────────────────────────────

    def start(self, run_id: str, state: AgentState) -> None:
        """Start a new run in the background; returns immediately."""
        self._events[run_id] = []
        self._active.add(run_id)
        self._executor.submit(self._drive, run_id, state)

    def resume(self, run_id: str, decision: dict[str, Any]) -> bool:
        """Resume a run paused at human approval (blocking; the remaining nodes
        are fast). Returns False if the run is not awaiting approval."""
        with self._lock_for(run_id):
            if self.status(run_id) != "awaiting_approval":
                return False
            self._active.add(run_id)
            self._events.setdefault(run_id, [])
            self._drive(run_id, Command(resume=decision))
            return True

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ── Internals ────────────────────────────────────────────────────────────

    def _lock_for(self, run_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(run_id, threading.Lock())

    def _publish(self, run_id: str, event: dict[str, Any]) -> None:
        events = self._events.setdefault(run_id, [])
        events.append({"seq": len(events), **event})

    def _drive(self, run_id: str, payload: Any) -> None:
        try:
            for chunk in self.graph.stream(payload, thread_config(run_id), stream_mode="updates"):
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        self._publish(run_id, {"type": "awaiting_approval"})
                        continue
                    update = update or {}
                    event: dict[str, Any] = {"type": "node", "node": node}
                    event.update({k: update[k] for k in _EVENT_FIELDS if k in update})
                    if update.get("errors"):
                        event["error"] = update["errors"][-1]
                    if "fabrication_report" in update and update["fabrication_report"]:
                        event["fabrication_passed"] = update["fabrication_report"].get("passed")
                    self._publish(run_id, event)
        except Exception as exc:  # noqa: BLE001 - nodes are guarded; this is a last resort
            logger.error(f"[run {run_id}] crashed: {exc}", exc_info=True)
            self._crashes[run_id] = f"Run crashed: {exc}"
        finally:
            self._active.discard(run_id)
            self._publish(run_id, {"type": "status", "status": self.status(run_id)})
