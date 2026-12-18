from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from langgraph.types import Command
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agent.a2a_client import A2ASpecialistClient
from app.agent.graph import GraphRuntime
from app.auth import (
    AgentDeps,
    UserIdentity,
    get_current_user,
    mint_dev_token,
    require_roles,
)
from app.config import Settings, get_settings
from app.guardrails.injection import check_input_guardrails
from app.guardrails.pii import mask_pii
from app.rag.retriever import HybridRetriever, get_retriever
from app.store import RuntimeStore, get_store
from app.tracing import current_trace_id, setup_tracing, submit_langfuse_score, traced_span


class DevTokenRequest(BaseModel):
    user_id: str = "alice"
    email: str = "alice@company.internal"
    name: str = "Alice Engineer"
    roles: list[str] = Field(default_factory=lambda: ["employee", "engineering", "ops"])
    tenant_id: str = "default"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = None


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    note: str = ""


class DocumentIngestRequest(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    source: str = Field(min_length=2, max_length=300)
    owner: str = Field(min_length=2, max_length=120)
    allowed_roles: list[str] = Field(min_length=1)
    classification: str = "internal"
    content: str = Field(min_length=10)


class FeedbackRequest(BaseModel):
    trace_id: str
    thread_id: str
    score: float = Field(ge=0.0, le=1.0)
    comment: str = ""


def _extract_interrupt_payload(snapshot: Any) -> dict[str, Any] | None:
    tasks = getattr(snapshot, "tasks", None) or ()
    for task in tasks:
        interrupts = getattr(task, "interrupts", None) or ()
        for item in interrupts:
            val = getattr(item, "value", None)
            if isinstance(val, dict):
                return val
    return None


def create_app(
    *,
    settings: Settings | None = None,
    use_memory_only: bool = False,
    force_mock_llm: bool = False,
) -> FastAPI:
    cfg = settings or get_settings()
    setup_tracing("company-agent-core", settings=cfg)

    graph_runtime = GraphRuntime(settings=cfg, use_memory_checkpointer=use_memory_only)
    retriever = HybridRetriever(settings=cfg, use_memory_only=use_memory_only) if use_memory_only else get_retriever()
    store = RuntimeStore(settings=cfg, use_memory_only=use_memory_only) if use_memory_only else get_store()
    a2a_client = A2ASpecialistClient(settings=cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await graph_runtime.startup()
        await retriever.ensure_seeded()
        yield
        await graph_runtime.shutdown()

    app = FastAPI(
        title="Company AI Agent Core (LangGraph + Pydantic AI + Strands)",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.graph_runtime = graph_runtime
    app.state.retriever = retriever
    app.state.store = store
    app.state.a2a_client = a2a_client
    app.state.force_mock_llm = force_mock_llm

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    FastAPIInstrumentor.instrument_app(app)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "company-agent-core",
            "environment": cfg.environment,
            "auth_mode": cfg.auth_mode,
        }

    # -- Auth endpoints --------------------------------------------------------

    @app.post("/api/auth/dev-token")
    async def issue_dev_token(req: DevTokenRequest) -> dict[str, Any]:
        token = mint_dev_token(
            user_id=req.user_id,
            email=req.email,
            name=req.name,
            roles=req.roles,
            tenant_id=req.tenant_id,
            settings=cfg,
        )
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "user_id": req.user_id,
                "email": req.email,
                "name": req.name,
                "roles": req.roles,
            },
        }

    @app.get("/api/auth/me")
    async def auth_me(user: UserIdentity = Depends(get_current_user)) -> dict[str, Any]:
        return {
            "user_id": user.user_id,
            "email": user.email,
            "name": user.name,
            "roles": list(user.roles),
            "tenant_id": user.tenant_id,
        }

    # -- Core chat execution (sync JSON + SSE streaming) -----------------------

    async def _run_chat_turn(req: ChatRequest, user: UserIdentity) -> dict[str, Any]:
        allowed_rl, remaining_rl = await store.check_rate_limit(user.user_id)
        if not allowed_rl:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded for user. Please retry in a minute.",
            )

        within_budget, remaining_tokens = await store.check_and_record_tokens(user.user_id, 0)
        if not within_budget:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Daily token budget exhausted for user.",
            )

        thread_id = req.thread_id or f"thr-{uuid4().hex[:12]}"
        with traced_span(
            "api.chat",
            {"user.id": user.user_id, "user.roles": ",".join(user.roles), "thread.id": thread_id},
        ):
            trace_id = current_trace_id()

            # Input guardrail: block prompt injection / secret extraction, mask PII before graph.
            input_rail = check_input_guardrails(
                req.message,
                pii_mask_fn=lambda t: mask_pii(t, enable_presidio=cfg.enable_presidio),
            )
            if not input_rail.allowed:
                await store.record_audit(
                    trace_id=trace_id,
                    thread_id=thread_id,
                    user_id=user.user_id,
                    roles=list(user.roles),
                    actor_type="core",
                    action="guardrail_block_input",
                    resource="input_rail",
                    status="blocked",
                    details={"reasons": input_rail.reasons},
                )
                return {
                    "status": "blocked",
                    "thread_id": thread_id,
                    "trace_id": trace_id,
                    "answer": (
                        "Your request was blocked by security guardrails because it contained "
                        f"disallowed prompt-injection or policy-bypass patterns ({', '.join(input_rail.reasons)})."
                    ),
                    "citations": [],
                    "abstained": True,
                    "escalated": False,
                    "guardrail_reasons": input_rail.reasons,
                    "events": [{"node": "input_guardrail", "action": "block", "reasons": input_rail.reasons}],
                    "cost_usd": 0.0,
                    "rate_limit_remaining": remaining_rl,
                }

            sanitized_message = input_rail.sanitized_text

            # Role-scoped Redis cache for fresh read-only queries (skip if resuming a thread).
            if req.thread_id is None:
                cached = await store.get_cached_response(sanitized_message, list(user.roles))
                if cached is not None:
                    return {
                        **cached,
                        "thread_id": thread_id,
                        "trace_id": trace_id,
                        "cached": True,
                        "rate_limit_remaining": remaining_rl,
                    }

            deps = AgentDeps(
                user=user,
                thread_id=thread_id,
                trace_id=trace_id,
                request_id=uuid4().hex,
            )
            config = {
                "configurable": {
                    "thread_id": thread_id,
                    "deps": deps,
                    "retriever": retriever,
                    "store": store,
                    "a2a_client": a2a_client,
                    "force_mock_llm": force_mock_llm,
                }
            }
            initial_state = {
                "message": sanitized_message,
                "thread_id": thread_id,
                "trace_id": trace_id,
                "events": [],
                "cost_usd": 0.0,
                "tokens_in": 0,
                "tokens_out": 0,
            }

            result_state = await graph_runtime.graph.ainvoke(initial_state, config=config)
            snapshot = await graph_runtime.graph.aget_state(config)
            interrupt_payload = _extract_interrupt_payload(snapshot)

            tokens_used = int(result_state.get("tokens_in", 0)) + int(result_state.get("tokens_out", 0))
            await store.check_and_record_tokens(user.user_id, tokens_used)

            if interrupt_payload is not None:
                await store.record_audit(
                    trace_id=trace_id,
                    thread_id=thread_id,
                    user_id=user.user_id,
                    roles=list(user.roles),
                    actor_type="core",
                    action="chat_paused_approval",
                    resource=str(interrupt_payload.get("tool_name", "")),
                    status="pending_approval",
                    cost_usd=float(result_state.get("cost_usd", 0.0)),
                    tokens_in=int(result_state.get("tokens_in", 0)),
                    tokens_out=int(result_state.get("tokens_out", 0)),
                    details={"approval_id": interrupt_payload.get("approval_id")},
                )
                return {
                    "status": "paused_for_approval",
                    "thread_id": thread_id,
                    "trace_id": trace_id,
                    "answer": (
                        f"Action '{interrupt_payload.get('tool_name')}' requires human approval "
                        f"(approval ID: {interrupt_payload.get('approval_id')}). "
                        "A separate approver can approve or reject it in the Approvals panel."
                    ),
                    "approval_request": interrupt_payload,
                    "citations": [],
                    "abstained": False,
                    "escalated": False,
                    "events": result_state.get("events", []),
                    "cost_usd": float(result_state.get("cost_usd", 0.0)),
                    "rate_limit_remaining": remaining_rl,
                    "remaining_token_budget": remaining_tokens,
                }

            response_payload = {
                "status": "completed",
                "thread_id": thread_id,
                "trace_id": trace_id,
                "answer": result_state.get("final_response", ""),
                "citations": result_state.get("citations", []),
                "abstained": bool(result_state.get("abstained", False)),
                "escalated": bool(result_state.get("escalated", False)),
                "escalation_reason": result_state.get("escalation_reason"),
                "triage": result_state.get("triage"),
                "specialist_result": result_state.get("specialist_result"),
                "events": result_state.get("events", []),
                "cost_usd": float(result_state.get("cost_usd", 0.0)),
                "tokens_in": int(result_state.get("tokens_in", 0)),
                "tokens_out": int(result_state.get("tokens_out", 0)),
                "cached": False,
                "rate_limit_remaining": remaining_rl,
            }

            await store.record_audit(
                trace_id=trace_id,
                thread_id=thread_id,
                user_id=user.user_id,
                roles=list(user.roles),
                actor_type="core",
                action="chat_complete",
                resource=str((result_state.get("triage") or {}).get("route", "rag")),
                status="escalated" if response_payload["escalated"] else "ok",
                cost_usd=response_payload["cost_usd"],
                tokens_in=response_payload["tokens_in"],
                tokens_out=response_payload["tokens_out"],
            )

            # Cache safe, deterministic RAG answers scoped by caller roles
            route = (result_state.get("triage") or {}).get("route")
            if route == "rag" and not response_payload["escalated"]:
                await store.set_cached_response(sanitized_message, list(user.roles), response_payload)

            return response_payload

    @app.post("/api/chat")
    async def chat(
        req: ChatRequest,
        user: UserIdentity = Depends(get_current_user),
    ) -> dict[str, Any]:
        return await _run_chat_turn(req, user)

    @app.post("/api/chat/stream")
    async def chat_stream(
        req: ChatRequest,
        user: UserIdentity = Depends(get_current_user),
    ) -> EventSourceResponse:
        async def event_generator() -> AsyncIterator[dict[str, str]]:
            yield {"event": "status", "data": json.dumps({"stage": "authenticated", "user": user.user_id})}
            try:
                result = await _run_chat_turn(req, user)
            except HTTPException as exc:
                yield {"event": "error", "data": json.dumps({"status_code": exc.status_code, "detail": exc.detail})}
                return

            for ev in result.get("events", []):
                yield {"event": "node", "data": json.dumps(ev)}

            answer = result.get("answer", "")
            # Stream answer in readable chunks for responsive Chat UI
            chunk_size = 48
            for idx in range(0, len(answer), chunk_size):
                yield {"event": "token", "data": json.dumps({"delta": answer[idx : idx + chunk_size]})}

            yield {"event": "done", "data": json.dumps(result)}

        return EventSourceResponse(event_generator())

    # -- Thread checkpoint inspection ------------------------------------------

    @app.get("/api/threads/{thread_id}")
    async def get_thread_state(
        thread_id: str,
        user: UserIdentity = Depends(get_current_user),
    ) -> dict[str, Any]:
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph_runtime.graph.aget_state(config)
        if snapshot is None or not snapshot.values:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")
        return {
            "thread_id": thread_id,
            "next_nodes": list(snapshot.next),
            "pending_interrupt": _extract_interrupt_payload(snapshot),
            "values": {
                "triage": snapshot.values.get("triage"),
                "final_response": snapshot.values.get("final_response"),
                "citations": snapshot.values.get("citations", []),
                "events": snapshot.values.get("events", []),
                "cost_usd": snapshot.values.get("cost_usd", 0.0),
            },
        }

    # -- Human-in-the-loop approvals -------------------------------------------

    @app.get("/api/approvals")
    async def list_approvals(
        status_filter: str | None = None,
        user: UserIdentity = Depends(get_current_user),
    ) -> dict[str, Any]:
        items = store.list_approvals(status_filter=status_filter)
        if not user.has_any_role({"approver", "admin"}):
            items = [i for i in items if i["requested_by"] == user.user_id]
        return {"approvals": items}

    @app.post("/api/approvals/{approval_id}/decision")
    async def decide_approval(
        approval_id: str,
        req: ApprovalDecisionRequest,
        approver: UserIdentity = Depends(require_roles("approver", "admin")),
    ) -> dict[str, Any]:
        try:
            approval = await store.decide_approval(
                approval_id=approval_id,
                approver_id=approver.user_id,
                approved=req.approved,
                note=req.note,
                allow_self_approval=False,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        # Resume the paused LangGraph thread from its Postgres checkpoint with original requester identity
        requester_identity = UserIdentity(
            user_id=approval.requested_by,
            email=f"{approval.requested_by}@company.internal",
            name=approval.requested_by,
            roles=tuple(approval.requester_roles),
        )
        trace_id = current_trace_id()
        deps = AgentDeps(
            user=requester_identity,
            thread_id=approval.thread_id,
            trace_id=trace_id,
            request_id=uuid4().hex,
        )
        config = {
            "configurable": {
                "thread_id": approval.thread_id,
                "deps": deps,
                "retriever": retriever,
                "store": store,
                "a2a_client": a2a_client,
                "force_mock_llm": force_mock_llm,
            }
        }
        resumed_state = await graph_runtime.graph.ainvoke(
            Command(
                resume={
                    "approved": req.approved,
                    "approver_id": approver.user_id,
                    "note": req.note,
                }
            ),
            config=config,
        )

        return {
            "approval": approval.to_dict(),
            "thread_id": approval.thread_id,
            "resumed_response": resumed_state.get("final_response", ""),
            "events": resumed_state.get("events", []),
        }

    # -- Knowledge base documents ----------------------------------------------

    @app.get("/api/documents")
    async def list_documents(user: UserIdentity = Depends(get_current_user)) -> dict[str, Any]:
        return {"documents": await retriever.list_documents(user)}

    @app.post("/api/documents")
    async def ingest_document(
        req: DocumentIngestRequest,
        user: UserIdentity = Depends(require_roles("admin", "ops", "hr", "finance", "engineering")),
    ) -> dict[str, Any]:
        result = await retriever.ingest_document(
            title=req.title,
            source=req.source,
            owner=req.owner,
            allowed_roles=req.allowed_roles,
            classification=req.classification,
            content=req.content,
        )
        await store.record_audit(
            trace_id=current_trace_id(),
            thread_id="ingest",
            user_id=user.user_id,
            roles=list(user.roles),
            actor_type="human",
            action="document_ingested",
            resource=result["id"],
            status="ok",
            details={"title": req.title, "allowed_roles": req.allowed_roles},
        )
        return {"document": result}

    # -- Feedback wired to Langfuse scores -------------------------------------

    @app.post("/api/feedback")
    async def submit_feedback(
        req: FeedbackRequest,
        user: UserIdentity = Depends(get_current_user),
    ) -> dict[str, Any]:
        entry = await store.record_feedback(
            trace_id=req.trace_id,
            thread_id=req.thread_id,
            user_id=user.user_id,
            score=req.score,
            comment=req.comment,
        )
        sent = await submit_langfuse_score(
            trace_id=req.trace_id,
            name="user-feedback",
            value=req.score,
            comment=req.comment,
            settings=cfg,
        )
        return {"feedback": entry, "langfuse_synced": sent}

    # -- Admin console APIs (audit log, cost dashboard, specialists, evals) ----

    @app.get("/api/admin/audit-logs")
    async def admin_audit_logs(
        limit: int = 100,
        _user: UserIdentity = Depends(require_roles("admin", "approver", "ops")),
    ) -> dict[str, Any]:
        return {"audit_logs": store.list_audits(limit=limit)}

    @app.get("/api/admin/costs")
    async def admin_costs(
        _user: UserIdentity = Depends(require_roles("admin", "approver", "finance", "ops")),
    ) -> dict[str, Any]:
        return store.cost_summary()

    @app.get("/api/admin/specialists")
    async def admin_specialists(
        _user: UserIdentity = Depends(require_roles("admin", "approver", "ops", "engineering")),
    ) -> dict[str, Any]:
        ops_card = await a2a_client.get_agent_card("ops-agent")
        research_card = await a2a_client.get_agent_card("research-agent")
        return {"specialists": [ops_card, research_card]}

    @app.get("/api/admin/evals")
    async def admin_evals(
        _user: UserIdentity = Depends(require_roles("admin", "approver", "engineering")),
    ) -> dict[str, Any]:
        eval_path = Path(__file__).resolve().parents[2] / "evals" / "golden.jsonl"
        cases: list[dict[str, Any]] = []
        if eval_path.exists():
            for line in eval_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    cases.append(json.loads(line))
        return {
            "total_cases": len(cases),
            "by_category": _count_by(cases, "category"),
            "cases": cases[:25],
        }

    return app


def _count_by(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        val = str(item.get(key, "unknown"))
        counts[val] = counts.get(val, 0) + 1
    return counts


app = create_app()
