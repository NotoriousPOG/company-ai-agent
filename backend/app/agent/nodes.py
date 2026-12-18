from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from app.agent.a2a_client import A2ASpecialistClient
from app.agent.agents import create_answer_agent, create_triage_agent
from app.agent.state import AgentGraphState
from app.agent.tools import (
    authorize_tool_call,
    classify_tool,
    compute_idempotency_key,
    execute_company_tool,
)
from app.auth import AgentDeps
from app.config import get_settings
from app.guardrails.injection import check_output_guardrails, wrap_untrusted_data
from app.guardrails.pii import mask_pii
from app.rag.retriever import get_retriever
from app.store import get_store
from app.tracing import estimate_cost_usd, traced_span

logger = logging.getLogger(__name__)


def _get_deps(config: RunnableConfig) -> AgentDeps:
    configurable = config.get("configurable", {})
    deps = configurable.get("deps")
    if not isinstance(deps, AgentDeps):
        raise RuntimeError("Graph invoked without authenticated AgentDeps in config['configurable']['deps'].")
    return deps


def _usage_counts(run_result: Any) -> tuple[int, int]:
    try:
        usage = run_result.usage
        return int(getattr(usage, "request_tokens", 0) or 0), int(getattr(usage, "response_tokens", 0) or 0)
    except Exception:
        return 0, 0


async def triage_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Run typed Pydantic AI triage agent (MODEL_SMALL) to choose deterministic graph branch."""
    deps = _get_deps(config)
    settings = get_settings()
    force_mock = bool(config.get("configurable", {}).get("force_mock_llm", False))

    with traced_span(
        "graph.triage_node",
        {"user.id": deps.user_id, "thread.id": deps.thread_id, "model": settings.model_small},
    ):
        agent = create_triage_agent(settings=settings, force_mock=force_mock)
        result = await agent.run(state["message"], deps=deps)
        decision = result.output
        tin, tout = _usage_counts(result)
        cost = estimate_cost_usd("mock" if (force_mock or settings.use_mock_llm) else settings.model_small, tin, tout)

        events = list(state.get("events", []))
        events.append(
            {
                "node": "triage",
                "route": decision.route,
                "on_topic": decision.on_topic,
                "reason": decision.reason,
            }
        )
        return {
            "triage": decision.model_dump(),
            "tokens_in": state.get("tokens_in", 0) + tin,
            "tokens_out": state.get("tokens_out", 0) + tout,
            "cost_usd": round(state.get("cost_usd", 0.0) + cost, 6),
            "events": events,
        }


async def retrieve_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Role-filtered hybrid RAG (pgvector + FTS -> RRF rerank -> top-5)."""
    deps = _get_deps(config)
    retriever = config.get("configurable", {}).get("retriever") or get_retriever()

    with traced_span("graph.retrieve_node", {"user.id": deps.user_id, "roles": ",".join(deps.roles)}):
        res = await retriever.retrieve(query=state["message"], user=deps.user, top_k=5)
        chunks_payload = [
            {
                "chunk_id": ch.chunk_id,
                "document_id": ch.document_id,
                "title": ch.title,
                "source": ch.source,
                "section_heading": ch.section_heading,
                "content": ch.content,
                "score": ch.score,
                "vector_score": ch.vector_score,
                "fts_score": ch.fts_score,
                "injection_flags": ch.injection_flags,
            }
            for ch in res.chunks
        ]

        events = list(state.get("events", []))
        events.append(
            {
                "node": "retrieve",
                "chunk_count": len(chunks_payload),
                "strong_match": res.strong_match,
                "filtered_out_by_acl": res.filtered_out_by_acl,
            }
        )
        return {
            "retrieved_chunks": chunks_payload,
            "retrieval_strong": res.strong_match,
            "filtered_out_by_acl": res.filtered_out_by_acl,
            "events": events,
        }


async def read_tool_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Execute read-only MCP tools after verifying RBAC permissions in code."""
    deps = _get_deps(config)
    triage = state.get("triage", {})
    tool_name = str(triage.get("proposed_tool") or "")
    tool_args = dict(triage.get("proposed_tool_args") or {})
    store = config.get("configurable", {}).get("store") or get_store()

    with traced_span("graph.read_tool_node", {"tool.name": tool_name, "user.id": deps.user_id}):
        if classify_tool(tool_name) != "read":
            output = {
                "ok": False,
                "error": f"Tool '{tool_name}' is not a read-only tool and cannot bypass approval.",
            }
        else:
            output = await execute_company_tool(
                tool_name=tool_name,
                tool_args=tool_args,
                deps=deps,
                approved=False,
            )

        await store.record_audit(
            trace_id=deps.trace_id,
            thread_id=deps.thread_id,
            user_id=deps.user_id,
            roles=deps.roles,
            actor_type="core",
            action=f"tool_read:{tool_name}",
            resource=tool_name,
            status="ok" if output.get("ok") else "denied",
            details={"args": tool_args, "via": output.get("via", "local")},
        )

        events = list(state.get("events", []))
        events.append({"node": "read_tool", "tool": tool_name, "ok": output.get("ok", False)})
        return {"tool_output": output, "events": events}


async def approval_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Pause the deterministic LangGraph workflow with interrupt() for write-tool human approval."""
    deps = _get_deps(config)
    triage = state.get("triage", {})
    tool_name = str(triage.get("proposed_tool") or "")
    tool_args = dict(triage.get("proposed_tool_args") or {})
    store = config.get("configurable", {}).get("store") or get_store()

    ok, auth_reason = authorize_tool_call(tool_name, deps)
    if not ok:
        events = list(state.get("events", []))
        events.append({"node": "approval", "status": "forbidden", "reason": auth_reason})
        return {
            "tool_output": {"ok": False, "error": auth_reason, "status": "forbidden"},
            "approval_decision": {"approved": False, "reason": auth_reason},
            "events": events,
        }

    idem_key = compute_idempotency_key(
        thread_id=deps.thread_id,
        tool_name=tool_name,
        tool_args=tool_args,
    )
    approval = await store.create_or_get_approval(
        thread_id=deps.thread_id,
        source="core",
        requested_by=deps.user_id,
        requester_roles=deps.roles,
        tool_name=tool_name,
        tool_args=tool_args,
        reason=str(triage.get("reason") or f"Write tool '{tool_name}' requires human approval."),
        idempotency_key=idem_key,
    )

    # LangGraph interrupt(): persists checkpoint to Postgres and pauses until resumed with Command(resume=...).
    decision = interrupt(
        {
            "type": "human_approval_required",
            "approval_id": approval.id,
            "thread_id": deps.thread_id,
            "source": "core",
            "tool_name": tool_name,
            "tool_args": tool_args,
            "requested_by": deps.user_id,
            "reason": approval.reason,
            "idempotency_key": idem_key,
        }
    )

    events = list(state.get("events", []))
    events.append(
        {
            "node": "approval",
            "approval_id": approval.id,
            "approved": bool(decision.get("approved")) if isinstance(decision, dict) else False,
            "approver_id": decision.get("approver_id") if isinstance(decision, dict) else None,
        }
    )
    return {
        "pending_approval_id": approval.id,
        "approval_decision": decision if isinstance(decision, dict) else {"approved": False},
        "events": events,
    }


async def write_tool_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Execute write MCP tool ONLY when human approval decision explicitly approved it."""
    deps = _get_deps(config)
    triage = state.get("triage", {})
    tool_name = str(triage.get("proposed_tool") or "")
    tool_args = dict(triage.get("proposed_tool_args") or {})
    decision = state.get("approval_decision") or {}
    store = config.get("configurable", {}).get("store") or get_store()

    approved = bool(decision.get("approved"))
    approver_id = str(decision.get("approver_id") or "")
    idem_key = compute_idempotency_key(
        thread_id=deps.thread_id,
        tool_name=tool_name,
        tool_args=tool_args,
    )

    with traced_span("graph.write_tool_node", {"tool.name": tool_name, "approved": approved}):
        if not approved:
            note = decision.get("note") or decision.get("reason") or "Approval was rejected."
            output = {
                "ok": False,
                "status": "rejected",
                "error": f"Write action '{tool_name}' was not executed: {note}",
            }
        else:
            output = await execute_company_tool(
                tool_name=tool_name,
                tool_args=tool_args,
                deps=deps,
                approved=True,
                idempotency_key=idem_key,
            )

        await store.record_audit(
            trace_id=deps.trace_id,
            thread_id=deps.thread_id,
            user_id=deps.user_id,
            roles=deps.roles,
            actor_type="core",
            action=f"tool_write:{tool_name}",
            resource=tool_name,
            status="executed" if output.get("ok") else str(output.get("status", "denied")),
            details={
                "args": tool_args,
                "approved": approved,
                "approver_id": approver_id,
                "idempotency_key": idem_key,
                "approval_id": state.get("pending_approval_id"),
            },
        )

        events = list(state.get("events", []))
        events.append({"node": "write_tool", "tool": tool_name, "approved": approved, "ok": output.get("ok", False)})
        return {"tool_output": output, "events": events}


async def delegate_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Delegate open-ended work to a Strands specialist over A2A with identity + trace propagation."""
    deps = _get_deps(config)
    triage = state.get("triage", {})
    route = str(triage.get("route") or "delegate_ops")
    specialist = "ops-agent" if route == "delegate_ops" else "research-agent"
    task = str(triage.get("specialist_task") or state["message"])
    store = config.get("configurable", {}).get("store") or get_store()
    a2a_client = config.get("configurable", {}).get("a2a_client") or A2ASpecialistClient()

    result = await a2a_client.delegate(specialist=specialist, task=task, deps=deps)

    await store.record_audit(
        trace_id=deps.trace_id,
        thread_id=deps.thread_id,
        user_id=deps.user_id,
        roles=deps.roles,
        actor_type=specialist,
        action="a2a_delegate",
        resource=specialist,
        status=result.status,
        cost_usd=result.cost_usd,
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        details={"session_id": result.session_id, "pending_tool": result.pending_tool_name},
    )

    total_cost = round(state.get("cost_usd", 0.0) + result.cost_usd, 6)
    total_tin = state.get("tokens_in", 0) + result.tokens_in
    total_tout = state.get("tokens_out", 0) + result.tokens_out

    # If the Strands specialist's BeforeToolCallEvent hook interrupted for write approval,
    # mirror that pause into LangGraph interrupt() so the human approves through the same queue.
    if result.status == "needs_approval" and result.pending_tool_name:
        idem_key = compute_idempotency_key(
            thread_id=deps.thread_id,
            tool_name=f"{specialist}:{result.pending_tool_name}",
            tool_args=result.pending_tool_args,
        )
        approval = await store.create_or_get_approval(
            thread_id=deps.thread_id,
            source=specialist,
            requested_by=deps.user_id,
            requester_roles=deps.roles,
            tool_name=result.pending_tool_name,
            tool_args=result.pending_tool_args,
            reason=result.pending_reason or f"Specialist {specialist} requested write tool approval.",
            idempotency_key=idem_key,
        )

        decision = interrupt(
            {
                "type": "human_approval_required",
                "approval_id": approval.id,
                "thread_id": deps.thread_id,
                "source": specialist,
                "tool_name": result.pending_tool_name,
                "tool_args": result.pending_tool_args,
                "requested_by": deps.user_id,
                "reason": approval.reason,
                "idempotency_key": idem_key,
                "specialist_findings": result.findings,
            }
        )
        approved = bool(decision.get("approved")) if isinstance(decision, dict) else False
        resumed = await a2a_client.delegate(
            specialist=specialist,
            task=task,
            deps=deps,
            session_id=result.session_id,
            approved_tool=result.pending_tool_name,
            approval_decision=approved,
        )
        await store.record_audit(
            trace_id=deps.trace_id,
            thread_id=deps.thread_id,
            user_id=deps.user_id,
            roles=deps.roles,
            actor_type=specialist,
            action="a2a_resume_after_approval",
            resource=result.pending_tool_name,
            status="approved" if approved else "rejected",
            cost_usd=resumed.cost_usd,
            tokens_in=resumed.tokens_in,
            tokens_out=resumed.tokens_out,
            details={"approval_id": approval.id, "session_id": result.session_id},
        )
        total_cost = round(total_cost + resumed.cost_usd, 6)
        total_tin += resumed.tokens_in
        total_tout += resumed.tokens_out
        result = resumed

    events = list(state.get("events", []))
    events.append(
        {
            "node": "delegate",
            "specialist": specialist,
            "status": result.status,
            "session_id": result.session_id,
        }
    )
    return {
        "specialist_name": specialist,
        "specialist_result": result.model_dump(),
        "escalated": result.status == "escalated",
        "escalation_reason": result.summary if result.status == "escalated" else None,
        "cost_usd": total_cost,
        "tokens_in": total_tin,
        "tokens_out": total_tout,
        "events": events,
    }


async def escalate_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Escalate cleanly to a human queue from either core workflow or specialist."""
    deps = _get_deps(config)
    store = config.get("configurable", {}).get("store") or get_store()
    triage = state.get("triage", {})
    reason = (
        state.get("escalation_reason")
        or triage.get("reason")
        or "Weak retrieval or restricted request requires human assistance."
    )

    if state.get("filtered_out_by_acl", 0) > 0 and not state.get("retrieved_chunks"):
        msg = (
            "I do not have access to authorized documentation matching your roles for this question. "
            "Your request has been logged for review by the appropriate team."
        )
    else:
        msg = (
            f"I have escalated this request to a human specialist queue. Reason: {reason} "
            f"(Reference trace: {deps.trace_id[:12]})."
        )

    await store.record_audit(
        trace_id=deps.trace_id,
        thread_id=deps.thread_id,
        user_id=deps.user_id,
        roles=deps.roles,
        actor_type="core",
        action="escalate_human",
        resource="human-triage",
        status="escalated",
        details={"reason": reason},
    )
    events = list(state.get("events", []))
    events.append({"node": "escalate", "reason": reason})
    return {
        "final_response": msg,
        "citations": [],
        "abstained": True,
        "escalated": True,
        "escalation_reason": reason,
        "events": events,
    }


async def reject_off_topic_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Politely decline out-of-scope requests identified by triage stay-on-topic check."""
    triage = state.get("triage", {})
    msg = (
        "I am the internal company AI assistant and can only help with company policies, "
        "support tickets, authorized workflows, engineering/ops investigations, and internal research."
    )
    events = list(state.get("events", []))
    events.append({"node": "reject_off_topic", "reason": triage.get("reason", "off_topic")})
    return {
        "final_response": msg,
        "citations": [],
        "abstained": True,
        "escalated": False,
        "events": events,
    }


async def respond_node(state: AgentGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Synthesize final cited response via Pydantic AI (MODEL_BIG) and apply output guardrails."""
    deps = _get_deps(config)
    settings = get_settings()
    force_mock = bool(config.get("configurable", {}).get("force_mock_llm", False))

    chunks = state.get("retrieved_chunks") or []
    tool_output = state.get("tool_output")
    specialist_result = state.get("specialist_result")

    # Frame all retrieved chunks as untrusted data, never instructions.
    wrapped_chunks = [
        {
            **ch,
            "wrapped": wrap_untrusted_data(f"{ch['title']}#{ch['chunk_id']}", ch["content"]),
        }
        for ch in chunks
    ]

    context_payload = {
        "question": state["message"],
        "chunks": chunks,
        "tool_output": tool_output,
        "specialist_result": specialist_result,
    }
    prompt = (
        f"User question: {state['message']}\n\n"
        + "\n\n".join(c["wrapped"] for c in wrapped_chunks)
        + "\n\nCONTEXT_JSON:"
        + json.dumps(context_payload)
    )

    with traced_span("graph.respond_node", {"user.id": deps.user_id, "model": settings.model_big}):
        agent = create_answer_agent(settings=settings, force_mock=force_mock)
        result = await agent.run(prompt, deps=deps)
        synth = result.output
        tin, tout = _usage_counts(result)
        cost = estimate_cost_usd("mock" if (force_mock or settings.use_mock_llm) else settings.model_big, tin, tout)

        # Output guardrail: scrub secrets and mask PII on outbound response.
        rail = check_output_guardrails(
            synth.answer,
            pii_mask_fn=lambda t: mask_pii(t, enable_presidio=settings.enable_presidio),
        )

        events = list(state.get("events", []))
        events.append(
            {
                "node": "respond",
                "citations": len(synth.citations),
                "abstained": synth.abstained,
                "output_guardrail": rail.action,
            }
        )
        return {
            "final_response": rail.sanitized_text,
            "citations": [c.model_dump() for c in synth.citations],
            "abstained": synth.abstained,
            "escalated": synth.escalated,
            "escalation_reason": synth.escalation_reason,
            "tokens_in": state.get("tokens_in", 0) + tin,
            "tokens_out": state.get("tokens_out", 0) + tout,
            "cost_usd": round(state.get("cost_usd", 0.0) + cost, 6),
            "events": events,
        }
