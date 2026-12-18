from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from opentelemetry import trace
from opentelemetry.propagate import extract
from strands.multiagent.a2a import A2AServer

from app.agent import build_research_strands_agent, run_research_task, verify_delegated_identity

PORT = int(os.getenv("PORT", "8202"))
A2A_SHARED_SECRET = os.getenv("A2A_SHARED_SECRET", "local-a2a-hmac-secret-replace-in-prod")

app = FastAPI(title="Strands Research Specialist (A2A)", version="0.1.0")

_a2a_server = A2AServer(
    agent_factory=lambda context_id: build_research_strands_agent(session_id=context_id),
    host="0.0.0.0",
    port=PORT,
    http_url=f"http://research-agent:{PORT}",
    version="0.1.0",
)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "service": "research-agent", "protocol": "a2a"}


@app.get("/.well-known/agent-card.json")
async def agent_card() -> dict[str, Any]:
    card = _a2a_server.public_agent_card
    return card.model_dump(by_alias=True, exclude_none=True)


@app.post("/a2a/delegate")
async def a2a_delegate(request: Request) -> dict[str, Any]:
    body = await request.json()
    params = body.get("params", {})
    metadata = params.get("metadata", {})
    message = params.get("message", {})

    user_id = str(metadata.get("user_id") or "")
    roles = [str(r) for r in metadata.get("roles", [])]
    trace_id = str(metadata.get("trace_id") or request.headers.get("X-Trace-Id", ""))
    session_id = str(metadata.get("session_id") or message.get("contextId") or "research-default")
    signature = str(metadata.get("identity_signature") or request.headers.get("X-Identity-Signature", ""))

    if not user_id or not roles or not verify_delegated_identity(
        user_id=user_id,
        roles=roles,
        trace_id=trace_id,
        signature=signature,
        secret=A2A_SHARED_SECRET,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid signed A2A identity metadata.",
        )

    parts = message.get("parts", [])
    task_text = "\n".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()

    parent_ctx = extract(dict(request.headers))
    tracer = trace.get_tracer("research-agent")
    with tracer.start_as_current_span("strands.research_agent.delegate", context=parent_ctx) as span:
        span.set_attribute("user.id", user_id)
        span.set_attribute("user.roles", ",".join(roles))
        result = run_research_task(
            task=task_text,
            user_id=user_id,
            roles=roles,
            session_id=session_id,
            trace_id=trace_id,
        )

    return {
        "jsonrpc": "2.0",
        "id": body.get("id", "1"),
        "result": result,
    }
