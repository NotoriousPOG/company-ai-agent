from __future__ import annotations

import logging
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    approval_node,
    delegate_node,
    escalate_node,
    read_tool_node,
    reject_off_topic_node,
    respond_node,
    retrieve_node,
    triage_node,
    write_tool_node,
)
from app.agent.state import AgentGraphState
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def _route_after_triage(state: AgentGraphState) -> str:
    triage = state.get("triage") or {}
    if not triage.get("on_topic", True) or triage.get("route") == "reject_off_topic":
        return "reject_off_topic"
    route = triage.get("route", "rag")
    if route == "tool_read":
        return "read_tool"
    if route == "tool_write":
        return "approval"
    if route in ("delegate_ops", "delegate_research"):
        return "delegate"
    if route == "escalate":
        return "escalate"
    return "retrieve"


def _route_after_retrieve(state: AgentGraphState) -> str:
    if not state.get("retrieval_strong", False):
        return "escalate"
    return "respond"


def _route_after_delegate(state: AgentGraphState) -> str:
    if state.get("escalated"):
        return "escalate"
    return "respond"


def build_core_graph(*, checkpointer: Any | None = None):
    """Compile the deterministic LangGraph state machine with checkpointing."""
    builder = StateGraph(AgentGraphState)

    builder.add_node("triage", triage_node)
    builder.add_node("retrieve", retrieve_node)
    builder.add_node("read_tool", read_tool_node)
    builder.add_node("approval", approval_node)
    builder.add_node("write_tool", write_tool_node)
    builder.add_node("delegate", delegate_node)
    builder.add_node("respond", respond_node)
    builder.add_node("escalate", escalate_node)
    builder.add_node("reject_off_topic", reject_off_topic_node)

    builder.add_edge(START, "triage")
    builder.add_conditional_edges(
        "triage",
        _route_after_triage,
        {
            "retrieve": "retrieve",
            "read_tool": "read_tool",
            "approval": "approval",
            "delegate": "delegate",
            "escalate": "escalate",
            "reject_off_topic": "reject_off_topic",
        },
    )
    builder.add_conditional_edges(
        "retrieve",
        _route_after_retrieve,
        {
            "respond": "respond",
            "escalate": "escalate",
        },
    )
    builder.add_edge("read_tool", "respond")
    builder.add_edge("approval", "write_tool")
    builder.add_edge("write_tool", "respond")
    builder.add_conditional_edges(
        "delegate",
        _route_after_delegate,
        {
            "respond": "respond",
            "escalate": "escalate",
        },
    )
    builder.add_edge("respond", END)
    builder.add_edge("escalate", END)
    builder.add_edge("reject_off_topic", END)

    return builder.compile(checkpointer=checkpointer or MemorySaver())


class GraphRuntime:
    """Manages AsyncPostgresSaver lifecycle with clean fallback to MemorySaver for local/unit tests."""

    def __init__(self, settings: Settings | None = None, *, use_memory_checkpointer: bool = False) -> None:
        self._settings = settings or get_settings()
        self._use_memory = use_memory_checkpointer
        self._pool: Any = None
        self._checkpointer: Any = None
        self.graph: Any = None

    async def startup(self) -> None:
        if not self._use_memory:
            try:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
                from psycopg_pool import AsyncConnectionPool

                self._pool = AsyncConnectionPool(
                    conninfo=self._settings.checkpoint_database_url,
                    max_size=10,
                    open=False,
                    kwargs={"autocommit": True, "prepare_threshold": 0},
                )
                await self._pool.open(wait=True, timeout=5.0)
                saver = AsyncPostgresSaver(self._pool)
                await saver.setup()
                self._checkpointer = saver
                self.graph = build_core_graph(checkpointer=saver)
                logger.info("LangGraph AsyncPostgresSaver initialized.")
                return
            except Exception as exc:
                logger.warning(
                    "Postgres checkpointer unavailable (%s); falling back to MemorySaver.",
                    exc,
                )
                if self._pool is not None:
                    try:
                        await self._pool.close()
                    except Exception:
                        pass
                    self._pool = None

        self._checkpointer = MemorySaver()
        self.graph = build_core_graph(checkpointer=self._checkpointer)

    async def shutdown(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
