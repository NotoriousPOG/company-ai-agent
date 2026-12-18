from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.hooks import WriteToolApprovalHook
from app.server import A2A_SHARED_SECRET, app


def _sign(user_id: str, roles: list[str], trace_id: str) -> str:
    canonical = f"{user_id}|{','.join(sorted(roles))}|{trace_id}".encode("utf-8")
    return hmac.new(A2A_SHARED_SECRET.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def test_agent_card_discovery() -> None:
    client = TestClient(app)
    resp = client.get("/.well-known/agent-card.json")
    assert resp.status_code == 200
    card = resp.json()
    assert "name" in card


def test_a2a_rejects_unsigned_identity() -> None:
    client = TestClient(app)
    resp = client.post(
        "/a2a/delegate",
        json={
            "jsonrpc": "2.0",
            "id": "1",
            "method": "message/send",
            "params": {
                "message": {"parts": [{"kind": "text", "text": "Investigate server 812"}]},
                "metadata": {"user_id": "olivia", "roles": ["ops"], "trace_id": "t1", "identity_signature": "bad"},
            },
        },
    )
    assert resp.status_code == 401


def test_a2a_ops_investigation_and_write_interrupt() -> None:
    client = TestClient(app)
    trace_id = "abcdef1234567890abcdef1234567890"
    sig = _sign("olivia", ["ops", "engineering"], trace_id)

    # Read-only investigation
    resp = client.post(
        "/a2a/delegate",
        json={
            "jsonrpc": "2.0",
            "id": "1",
            "method": "message/send",
            "params": {
                "message": {"parts": [{"kind": "text", "text": "Investigate server-812 OOM"}]},
                "metadata": {
                    "user_id": "olivia",
                    "roles": ["ops", "engineering"],
                    "trace_id": trace_id,
                    "session_id": "sess-1",
                    "identity_signature": sig,
                },
            },
        },
    )
    assert resp.status_code == 200
    res = resp.json()["result"]
    assert res["status"] == "completed"
    assert "invoice_pdf_cache" in res["summary"]

    # Write remediation pauses for approval
    rem = client.post(
        "/a2a/delegate",
        json={
            "jsonrpc": "2.0",
            "id": "2",
            "method": "message/send",
            "params": {
                "message": {"parts": [{"kind": "text", "text": "Restart payment-worker on server-812"}]},
                "metadata": {
                    "user_id": "olivia",
                    "roles": ["ops", "engineering"],
                    "trace_id": trace_id,
                    "session_id": "sess-1",
                    "identity_signature": sig,
                },
            },
        },
    )
    assert rem.status_code == 200
    assert rem.json()["result"]["status"] == "needs_approval"
    assert rem.json()["result"]["pending_tool_name"] == "restart_service"


def test_strands_before_tool_call_hook_interrupts_writes_and_blocks_unauthorized_roles() -> None:
    hook = WriteToolApprovalHook()
    interrupted: list[tuple[str, object]] = []

    # 1. Unauthorized role gets cancelled immediately
    unauth_event = SimpleNamespace(
        tool_use={"name": "get_server_metrics", "input": {"server_id": "server-812"}},
        invocation_state={"roles": ["employee"]},
        cancel_tool=False,
        interrupt=lambda name, reason=None: interrupted.append((name, reason)),
    )
    hook.before_tool_call(unauth_event)  # type: ignore[arg-type]
    assert isinstance(unauth_event.cancel_tool, str)
    assert "RBAC denied" in unauth_event.cancel_tool

    # 2. Authorized ops role calling write tool without approval triggers interrupt()
    write_event = SimpleNamespace(
        tool_use={"name": "restart_service", "input": {"server_id": "server-812", "service": "payment-worker"}},
        invocation_state={"roles": ["ops"], "approved": False},
        cancel_tool=False,
        interrupt=lambda name, reason=None: (interrupted.append((name, reason)), {"approved": False})[1],
    )
    hook.before_tool_call(write_event)  # type: ignore[arg-type]
    assert len(interrupted) == 1
    assert interrupted[0][0] == "write-tool"
    assert isinstance(write_event.cancel_tool, str)
