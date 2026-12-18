from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


class Citation(BaseModel):
    document_id: str
    title: str
    source: str
    section_heading: str = ""
    score: float = 0.0


class TriageDecision(BaseModel):
    """Typed structured output from the Pydantic AI triage agent (MODEL_SMALL)."""

    route: Literal[
        "rag",
        "tool_read",
        "tool_write",
        "delegate_ops",
        "delegate_research",
        "escalate",
        "reject_off_topic",
    ]
    on_topic: bool = True
    reason: str
    proposed_tool: str | None = None
    proposed_tool_args: dict[str, Any] = Field(default_factory=dict)
    specialist_task: str | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class SynthesizedAnswer(BaseModel):
    """Typed structured output from the Pydantic AI response agent (MODEL_BIG)."""

    answer: str
    citations: list[Citation] = Field(default_factory=list)
    abstained: bool = False
    escalated: bool = False
    escalation_reason: str | None = None


class SpecialistResult(BaseModel):
    """Normalized result returned from a Strands specialist over A2A."""

    specialist: str
    session_id: str
    status: Literal["completed", "needs_approval", "escalated", "error"]
    summary: str
    findings: list[str] = Field(default_factory=list)
    pending_tool_name: str | None = None
    pending_tool_args: dict[str, Any] = Field(default_factory=dict)
    pending_reason: str | None = None
    trace_id: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


class AgentGraphState(TypedDict, total=False):
    message: str
    thread_id: str
    trace_id: str
    triage: dict[str, Any]
    retrieved_chunks: list[dict[str, Any]]
    retrieval_strong: bool
    filtered_out_by_acl: int
    tool_output: dict[str, Any]
    pending_approval_id: str | None
    approval_decision: dict[str, Any] | None
    specialist_name: str | None
    specialist_result: dict[str, Any] | None
    final_response: str
    citations: list[dict[str, Any]]
    abstained: bool
    escalated: bool
    escalation_reason: str | None
    cost_usd: float
    tokens_in: int
    tokens_out: int
    events: list[dict[str, Any]]
