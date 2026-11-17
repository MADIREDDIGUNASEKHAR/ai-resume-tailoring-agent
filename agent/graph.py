"""StateGraph definition for the resume tailoring agent.

analyze_job -> tailor_resume -> score_match
score_match --(score >= threshold OR revision_count >= MAX_REVISIONS)--> fabrication_check
score_match --(otherwise)--> revise_resume -> score_match
fabrication_check --(fail, first time)--> revise_resume
fabrication_check --(pass, or fail after the one fabrication revision)--> human_approval
human_approval [interrupt] --(approved)--> save_docx -> send_email -> END
human_approval --(rejected)--> END
Any node error --> END
"""
from collections.abc import Callable
from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.checkpoint import get_checkpointer
from agent.llm import LLMClient, get_llm_client
from agent.nodes import AgentConfig, make_nodes
from agent.state import AgentState

RunStatus = Literal["not_started", "running", "awaiting_approval", "completed", "rejected", "failed"]


class _LazyLLM:
    """Defers creating the real Groq client until the first LLM call."""

    def structured(self, schema, system, user):  # type: ignore[no-untyped-def]
        return get_llm_client().structured(schema, system, user)

    def text(self, system: str, user: str) -> str:
        return get_llm_client().text(system, user)


def _failed(state: AgentState) -> bool:
    return bool(state.get("errors"))


def _then(target: str) -> Callable[[AgentState], str]:
    """Linear edge that short-circuits to END if the previous node failed."""

    def route(state: AgentState) -> str:
        return END if _failed(state) else target

    return route


def build_graph(
    llm: LLMClient | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    config: AgentConfig | None = None,
) -> CompiledStateGraph:
    cfg = config or AgentConfig()
    nodes = make_nodes(llm or _LazyLLM(), cfg)

    def route_after_score(state: AgentState) -> str:
        if _failed(state):
            return END
        score = state.get("match_score") or 0
        if score >= cfg.match_threshold or state.get("revision_count", 0) >= cfg.max_revisions:
            return "fabrication_check"
        return "revise_resume"

    def route_after_fabrication(state: AgentState) -> str:
        if _failed(state):
            return END
        report = state.get("fabrication_report") or {}
        if report.get("passed"):
            return "human_approval"
        if not state.get("fabrication_revision_done"):
            return "revise_resume"  # one fabrication-driven revision only
        return "human_approval"  # still flagged: the human sees the report and decides

    def route_after_approval(state: AgentState) -> str:
        if _failed(state):
            return END
        return "save_docx" if state.get("approved") is True else END

    g = StateGraph(AgentState)
    for name, fn in nodes.items():
        g.add_node(name, fn)

    g.add_edge(START, "analyze_job")
    g.add_conditional_edges("analyze_job", _then("tailor_resume"), ["tailor_resume", END])
    g.add_conditional_edges("tailor_resume", _then("score_match"), ["score_match", END])
    g.add_conditional_edges(
        "score_match", route_after_score, ["fabrication_check", "revise_resume", END]
    )
    g.add_conditional_edges("revise_resume", _then("score_match"), ["score_match", END])
    g.add_conditional_edges(
        "fabrication_check", route_after_fabrication, ["human_approval", "revise_resume", END]
    )
    g.add_conditional_edges("human_approval", route_after_approval, ["save_docx", END])
    g.add_conditional_edges("save_docx", _then("send_email"), ["send_email", END])
    g.add_edge("send_email", END)

    return g.compile(checkpointer=checkpointer if checkpointer is not None else get_checkpointer())


def thread_config(thread_id: str | int) -> dict[str, Any]:
    return {"configurable": {"thread_id": str(thread_id)}}


def pending_interrupt(graph: CompiledStateGraph, thread_id: str | int) -> dict[str, Any] | None:
    """Return the approval payload if this thread is paused at an interrupt."""
    snapshot = graph.get_state(thread_config(thread_id))
    for task in snapshot.tasks:
        for intr in task.interrupts:
            return intr.value
    return None


def run_status(graph: CompiledStateGraph, thread_id: str | int) -> RunStatus:
    snapshot = graph.get_state(thread_config(thread_id))
    values: AgentState = snapshot.values or {}  # type: ignore[assignment]
    if not values:
        return "not_started"
    if values.get("errors"):
        return "failed"
    if pending_interrupt(graph, thread_id) is not None:
        return "awaiting_approval"
    if snapshot.next:
        return "running"
    if values.get("approved") is False:
        return "rejected"
    return "completed"
