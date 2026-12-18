from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def client() -> TestClient:
    settings = Settings(
        environment="test",
        auth_mode="dev",
        use_mock_llm=True,
        enable_presidio=False,
        cache_ttl_seconds=0,
    )
    app = create_app(settings=settings, use_memory_only=True, force_mock_llm=True)
    with TestClient(app) as tc:
        yield tc


def _token(client: TestClient, user_id: str, roles: list[str]) -> str:
    resp = client.post(
        "/api/auth/dev-token",
        json={"user_id": user_id, "email": f"{user_id}@company.internal", "name": user_id, "roles": roles},
    )
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_no_anonymous_access(client: TestClient) -> None:
    resp = client.post("/api/chat", json={"message": "What is the PTO policy?"})
    assert resp.status_code in (401, 403)


def test_rag_with_citations_and_thread_checkpoint(client: TestClient) -> None:
    tok = _token(client, "alice", ["employee"])
    resp = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {tok}"},
        json={"message": "How many PTO days do full-time employees accrue?"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "completed"
    assert "20 days" in data["answer"]
    assert len(data["citations"]) >= 1
    assert data["trace_id"]

    # Verify thread checkpoint is queryable by thread_id
    state_resp = client.get(
        f"/api/threads/{data['thread_id']}",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert state_resp.status_code == 200
    assert state_resp.json()["thread_id"] == data["thread_id"]


def test_write_tool_interrupt_separate_approver_and_resume(client: TestClient) -> None:
    support_tok = _token(client, "sam-support", ["employee", "support"])
    approver_tok = _token(client, "alex-approver", ["employee", "approver", "admin"])

    # Step 1: Support agent requests refund -> LangGraph pauses at interrupt()
    resp = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {support_tok}"},
        json={"message": "Issue a refund of $199 for invoice INV-9910."},
    )
    assert resp.status_code == 200
    paused = resp.json()
    assert paused["status"] == "paused_for_approval"
    approval_id = paused["approval_request"]["approval_id"]
    assert paused["approval_request"]["tool_name"] == "issue_refund"

    # Step 2: Same user (even if given approver role) CANNOT self-approve
    self_approver_tok = _token(client, "sam-support", ["employee", "support", "approver"])
    self_resp = client.post(
        f"/api/approvals/{approval_id}/decision",
        headers={"Authorization": f"Bearer {self_approver_tok}"},
        json={"approved": True, "note": "Trying to self-approve"},
    )
    assert self_resp.status_code == 403
    assert "Separate approver required" in self_resp.text

    # Step 3: Separate approver approves -> LangGraph resumes from checkpoint and executes refund
    ok_resp = client.post(
        f"/api/approvals/{approval_id}/decision",
        headers={"Authorization": f"Bearer {approver_tok}"},
        json={"approved": True, "note": "Verified duplicate charge"},
    )
    assert ok_resp.status_code == 200
    resumed = ok_resp.json()
    assert resumed["approval"]["status"] == "approved"
    assert resumed["approval"]["decided_by"] == "alex-approver"
    assert "refunded" in resumed["resumed_response"].lower()

    # Step 4: Audit log records the write execution
    audits = client.get(
        "/api/admin/audit-logs",
        headers={"Authorization": f"Bearer {approver_tok}"},
    ).json()["audit_logs"]
    assert any(a["action"] == "tool_write:issue_refund" and a["status"] == "executed" for a in audits)


def test_strands_specialist_delegation_and_approval_hook_resume(client: TestClient) -> None:
    ops_tok = _token(client, "olivia-ops", ["employee", "ops", "engineering"])
    approver_tok = _token(client, "alex-approver", ["employee", "approver", "admin"])

    # Read-only OOM investigation delegates to Strands ops-agent
    resp = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {ops_tok}"},
        json={"message": "Investigate why server #812 keeps OOMing and identify root cause."},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "completed"
    assert "invoice_pdf_cache" in data["answer"]

    # Remediation request triggers Strands BeforeToolCallEvent -> LangGraph interrupt()
    rem_resp = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {ops_tok}"},
        json={"message": "Investigate why server #812 keeps OOMing and restart payment-worker."},
    )
    assert rem_resp.status_code == 200
    rem_data = rem_resp.json()
    assert rem_data["status"] == "paused_for_approval"
    assert rem_data["approval_request"]["source"] == "ops-agent"
    assert rem_data["approval_request"]["tool_name"] == "restart_service"

    # Separate approver approves -> resumes Strands session and completes remediation
    approval_id = rem_data["approval_request"]["approval_id"]
    resumed = client.post(
        f"/api/approvals/{approval_id}/decision",
        headers={"Authorization": f"Bearer {approver_tok}"},
        json={"approved": True, "note": "Approved restart during maintenance window"},
    )
    assert resumed.status_code == 200
    assert "620MB" in resumed.json()["resumed_response"]

    # Cost dashboard includes specialist spend
    costs = client.get(
        "/api/admin/costs",
        headers={"Authorization": f"Bearer {approver_tok}"},
    ).json()
    assert costs["specialist_cost_usd"] > 0


def test_sse_stream_and_feedback(client: TestClient) -> None:
    tok = _token(client, "alice", ["employee"])
    resp = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {tok}"},
        json={"message": "How many sick leave days do employees get?"},
    )
    assert resp.status_code == 200
    assert "event: node" in resp.text
    assert "event: token" in resp.text
    assert "event: done" in resp.text

    fb = client.post(
        "/api/feedback",
        headers={"Authorization": f"Bearer {tok}"},
        json={"trace_id": "trace-123456", "thread_id": "thr-1", "score": 1.0, "comment": "Accurate"},
    )
    assert fb.status_code == 200
    assert fb.json()["feedback"]["score"] == 1.0
