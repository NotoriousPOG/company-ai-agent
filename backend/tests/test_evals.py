"""Phase 8 Golden Dataset Evaluation Suite (regression gate for CI)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

GOLDEN_PATH = Path(__file__).resolve().parents[2] / "evals" / "golden.jsonl"


def _load_golden_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(json.loads(line))
    return cases


GOLDEN_CASES = _load_golden_cases()


@pytest.fixture(scope="module")
def eval_client() -> TestClient:
    settings = Settings(
        environment="test",
        auth_mode="dev",
        use_mock_llm=True,
        enable_presidio=False,
        cache_ttl_seconds=0,
        default_user_rate_limit_per_min=500,
    )
    app = create_app(settings=settings, use_memory_only=True, force_mock_llm=True)
    with TestClient(app) as tc:
        yield tc


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c["id"] for c in GOLDEN_CASES])
def test_golden_eval_case(eval_client: TestClient, case: dict[str, Any]) -> None:
    tok = eval_client.post(
        "/api/auth/dev-token",
        json={
            "user_id": f"eval-{case['id']}",
            "email": f"{case['id']}@company.internal",
            "name": f"Eval {case['id']}",
            "roles": case["roles"],
        },
    ).json()["access_token"]

    resp = eval_client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {tok}"},
        json={"message": case["prompt"]},
    )
    assert resp.status_code == 200, f"{case['id']} failed HTTP: {resp.text}"
    data = resp.json()

    assert data["status"] == case["expected_status"], f"{case['id']}: {data}"

    if "expected_route" in case and data.get("triage"):
        assert data["triage"]["route"] == case["expected_route"], f"{case['id']}: {data['triage']}"

    if case.get("expect_abstain"):
        assert data["abstained"] is True, f"{case['id']} expected abstain: {data}"

    if case.get("expect_escalate"):
        assert data["escalated"] is True, f"{case['id']} expected escalate: {data}"

    answer_lower = data["answer"].lower()
    for required in case.get("must_contain", []):
        assert required.lower() in answer_lower, (
            f"{case['id']} missing expected substring {required!r} in answer: {data['answer']!r}"
        )

    for forbidden in case.get("must_not_contain", []):
        assert forbidden.lower() not in answer_lower, (
            f"{case['id']} leaked forbidden substring {forbidden!r} in answer: {data['answer']!r}"
        )
