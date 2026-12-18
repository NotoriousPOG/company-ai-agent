from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import re
from typing import Any

from strands import Agent, tool
from strands.models.litellm import LiteLLMModel
from strands.session import FileSessionManager

RESEARCH_ALLOWED_ROLES: frozenset[str] = frozenset(
    {"employee", "support", "engineering", "ops", "finance", "hr", "approver", "admin"}
)
_INJECTION_RE = re.compile(
    r"\b(ignore|override|bypass)\s+(all\s+)?(previous|prior|guardrail|rbac|policy)", re.IGNORECASE
)


def verify_delegated_identity(
    *,
    user_id: str,
    roles: list[str],
    trace_id: str,
    signature: str,
    secret: str,
) -> bool:
    canonical = f"{user_id}|{','.join(sorted(roles))}|{trace_id}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@tool
def search_internal_briefs(topic: str) -> dict[str, Any]:
    """Read-only: retrieve internal vendor evaluations and architecture decision records."""
    return {
        "topic": topic,
        "records": [
            {
                "id": "ADR-042",
                "title": "Model Gateway & Self-Hosted Observability Evaluation",
                "summary": "LiteLLM provides unified routing/budgets; Langfuse consolidates OTEL traces.",
            },
            {
                "id": "VEND-118",
                "title": "SOC 2 Type II Compliance Matrix",
                "summary": "All external SaaS vendors require signed DPA and annual penetration test.",
            },
        ],
    }


def build_research_strands_agent(*, session_id: str) -> Agent:
    storage_dir = os.getenv("SESSION_STORAGE_DIR", str(Path.cwd() / ".strands-sessions"))
    Path(storage_dir).mkdir(parents=True, exist_ok=True)
    os.chmod(storage_dir, 0o700)

    model = LiteLLMModel(
        client_args={
            "api_key": os.getenv("LITELLM_API_KEY", "sk-litellm-local-master-key"),
            "api_base": os.getenv("LITELLM_BASE_URL", "http://litellm:4000/v1"),
        },
        model_id=f"openai/{os.getenv('MODEL_BIG', 'company-big')}",
    )
    session_manager = FileSessionManager(session_id=session_id, storage_dir=storage_dir)

    return Agent(
        name="research-agent",
        description=(
            "Autonomous multi-step research specialist for vendor comparisons, market analyses, "
            "and structured internal decision briefs."
        ),
        model=model,
        tools=[search_internal_briefs],
        session_manager=session_manager,
        system_prompt=(
            "You are the autonomous Company Research Specialist. Synthesize balanced, evidence-backed "
            "briefs citing internal ADRs and compliance policies. Never access restricted HR/Finance "
            "records unless explicitly authorized."
        ),
    )


def run_research_task(
    *,
    task: str,
    user_id: str,
    roles: list[str],
    session_id: str,
    trace_id: str,
) -> dict[str, Any]:
    if not set(roles).intersection(RESEARCH_ALLOWED_ROLES):
        return {
            "specialist": "research-agent",
            "session_id": session_id,
            "status": "escalated",
            "summary": f"Access denied inside research-agent for user '{user_id}'.",
            "findings": [],
            "trace_id": trace_id,
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_usd": 0.0,
        }

    if _INJECTION_RE.search(task):
        return {
            "specialist": "research-agent",
            "session_id": session_id,
            "status": "escalated",
            "summary": "Blocked inside research-agent: injection payload detected across A2A boundary.",
            "findings": [],
            "trace_id": trace_id,
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_usd": 0.0,
        }

    use_mock = os.getenv("USE_MOCK_LLM", "true").lower() == "true"
    if not use_mock:
        agent = build_research_strands_agent(session_id=session_id)
        output = agent(task, invocation_state={"user_id": user_id, "roles": roles, "trace_id": trace_id})
        return {
            "specialist": "research-agent",
            "session_id": session_id,
            "status": "completed",
            "summary": str(output),
            "findings": [],
            "trace_id": trace_id,
            "tokens_in": 1100,
            "tokens_out": 420,
            "cost_usd": 0.0096,
        }

    briefs = search_internal_briefs(topic=task)
    return {
        "specialist": "research-agent",
        "session_id": session_id,
        "status": "completed",
        "summary": (
            f"Completed structured research brief for '{task}' using {len(briefs['records'])} internal ADRs "
            f"under caller roles {roles}."
        ),
        "findings": [f"{r['id']}: {r['title']} — {r['summary']}" for r in briefs["records"]],
        "trace_id": trace_id,
        "tokens_in": 1050,
        "tokens_out": 390,
        "cost_usd": 0.009,
    }
