from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai.mcp import MCPToolset, StreamableHttpTransport

from app.auth import AgentDeps, sign_a2a_identity
from app.config import Settings, get_settings
from app.tracing import propagation_headers

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolPolicy:
    name: str
    kind: Literal["read", "write"]
    allowed_roles: frozenset[str]
    description: str


# Explicit read/write classification and role ACLs enforced in code.
TOOL_REGISTRY: dict[str, ToolPolicy] = {
    "lookup_ticket": ToolPolicy(
        name="lookup_ticket",
        kind="read",
        allowed_roles=frozenset({"support", "engineering", "ops", "approver", "admin"}),
        description="Look up a support or incident ticket by ID.",
    ),
    "get_server_metrics": ToolPolicy(
        name="get_server_metrics",
        kind="read",
        allowed_roles=frozenset({"engineering", "ops", "approver", "admin"}),
        description="Read CPU, memory RSS, and OOM kill counts for a server.",
    ),
    "search_server_logs": ToolPolicy(
        name="search_server_logs",
        kind="read",
        allowed_roles=frozenset({"engineering", "ops", "approver", "admin"}),
        description="Search structured logs for a server or service.",
    ),
    "list_recent_deployments": ToolPolicy(
        name="list_recent_deployments",
        kind="read",
        allowed_roles=frozenset({"engineering", "ops", "approver", "admin"}),
        description="List recent deployments targeting a server or cluster.",
    ),
    "issue_refund": ToolPolicy(
        name="issue_refund",
        kind="write",
        allowed_roles=frozenset({"support", "finance", "approver", "admin"}),
        description="Issue a customer billing refund (WRITE: always requires human approval).",
    ),
    "restart_service": ToolPolicy(
        name="restart_service",
        kind="write",
        allowed_roles=frozenset({"ops", "engineering", "approver", "admin"}),
        description="Restart a production service on a host (WRITE: always requires human approval).",
    ),
    "create_escalation_ticket": ToolPolicy(
        name="create_escalation_ticket",
        kind="write",
        allowed_roles=frozenset({"employee", "support", "engineering", "ops", "finance", "hr", "approver", "admin"}),
        description="Create a human escalation ticket (WRITE: requires approval for external escalation).",
    ),
}

READ_TOOLS: frozenset[str] = frozenset(k for k, v in TOOL_REGISTRY.items() if v.kind == "read")
WRITE_TOOLS: frozenset[str] = frozenset(k for k, v in TOOL_REGISTRY.items() if v.kind == "write")


def classify_tool(tool_name: str) -> Literal["read", "write", "unknown"]:
    policy = TOOL_REGISTRY.get(tool_name)
    return policy.kind if policy else "unknown"


def authorize_tool_call(tool_name: str, deps: AgentDeps) -> tuple[bool, str]:
    policy = TOOL_REGISTRY.get(tool_name)
    if policy is None:
        return False, f"Unknown tool '{tool_name}'."
    if not deps.user.has_any_role(policy.allowed_roles):
        return (
            False,
            f"Access denied: user '{deps.user_id}' with roles {deps.roles} "
            f"is not authorized to invoke '{tool_name}' (requires one of {sorted(policy.allowed_roles)}).",
        )
    return True, "authorized"


def compute_idempotency_key(
    *,
    thread_id: str,
    tool_name: str,
    tool_args: dict[str, Any],
) -> str:
    canonical = json.dumps(
        {"thread_id": thread_id, "tool_name": tool_name, "tool_args": tool_args},
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def build_mcp_toolset(deps: AgentDeps, settings: Settings | None = None) -> MCPToolset:
    """Create a Pydantic AI MCPToolset carrying signed user identity & OTEL trace headers."""
    cfg = settings or get_settings()
    sig = sign_a2a_identity(
        user_id=deps.user_id,
        roles=deps.roles,
        trace_id=deps.trace_id,
        secret=cfg.a2a_shared_secret,
    )
    headers = {
        "X-User-Id": deps.user_id,
        "X-User-Roles": ",".join(deps.roles),
        "X-Trace-Id": deps.trace_id,
        "X-Identity-Signature": sig,
        **propagation_headers(),
    }
    transport = StreamableHttpTransport(url=cfg.mcp_company_tools_url, headers=headers)
    return MCPToolset(transport)


# Deterministic in-process fallback when the MCP container is not started (unit tests/dev)
_FALLBACK_TICKETS: dict[str, dict[str, Any]] = {
    "TKT-1042": {
        "ticket_id": "TKT-1042",
        "customer": "Acme Logistics",
        "status": "open",
        "priority": "high",
        "summary": "Customer requesting $199 refund on duplicate monthly invoice INV-9910.",
        "plan": "monthly",
        "days_since_charge": 6,
        "api_calls_used": 18,
    },
    "INC-812": {
        "ticket_id": "INC-812",
        "customer": "Internal SRE",
        "status": "investigating",
        "priority": "critical",
        "summary": "server-812 payment-worker container OOMKilled 4 times in 3 hours.",
    },
}


async def execute_company_tool(
    *,
    tool_name: str,
    tool_args: dict[str, Any],
    deps: AgentDeps,
    approved: bool = False,
    idempotency_key: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Enforce RBAC + write-approval gate in code, then execute via MCP (or local fallback)."""
    ok, reason = authorize_tool_call(tool_name, deps)
    if not ok:
        return {"ok": False, "error": reason, "status": "forbidden"}

    kind = classify_tool(tool_name)
    if kind == "write" and not approved:
        return {
            "ok": False,
            "error": f"Write tool '{tool_name}' blocked: human approval is required.",
            "status": "approval_required",
        }

    cfg = settings or get_settings()
    payload_args = dict(tool_args)
    if idempotency_key:
        payload_args["idempotency_key"] = idempotency_key

    # Try live MCP tool server first
    try:
        toolset = build_mcp_toolset(deps, settings=cfg)
        async with toolset:
            result = await toolset.direct_call_tool(tool_name, payload_args)
            if isinstance(result, dict):
                return {"ok": True, "via": "mcp", "result": result}
            return {"ok": True, "via": "mcp", "result": {"output": str(result)}}
    except Exception as exc:
        logger.debug("MCP server call failed for %s (%s); using local fallback.", tool_name, exc)

    # Local fallback implementation for offline / unit-test execution
    if tool_name == "lookup_ticket":
        tid = str(payload_args.get("ticket_id", "TKT-1042")).upper()
        ticket = _FALLBACK_TICKETS.get(tid)
        if not ticket:
            return {"ok": False, "via": "fallback", "error": f"Ticket {tid} not found."}
        return {"ok": True, "via": "fallback", "result": ticket}

    if tool_name == "get_server_metrics":
        server_id = str(payload_args.get("server_id", "server-812"))
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "server_id": server_id,
                "memory_limit_mb": 4096,
                "memory_rss_mb": 3980,
                "oom_kills_6h": 4,
                "cpu_percent": 68.4,
                "top_process": "payment-worker (v2.14.0)",
            },
        }

    if tool_name == "search_server_logs":
        server_id = str(payload_args.get("server_id", "server-812"))
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "server_id": server_id,
                "matches": [
                    "2026-12-15T22:14:02Z kernel: Out of memory: Killed process 4120 (payment-worker) total-vm:4210MB",
                    "2026-12-15T22:13:55Z payment-worker WARN unbounded invoice_pdf_cache reached 48,200 entries",
                ],
            },
        }

    if tool_name == "list_recent_deployments":
        server_id = str(payload_args.get("server_id", "server-812"))
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "server_id": server_id,
                "deployments": [
                    {
                        "release": "v2.14.0",
                        "deployed_at": "2026-12-15T19:00:00Z",
                        "commit": "a7c91e2",
                        "summary": "Enable in-memory PDF invoice caching in payment-worker",
                    }
                ],
            },
        }

    if tool_name == "issue_refund":
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "refund_id": f"REF-{(idempotency_key or '000000')[:8].upper()}",
                "invoice_id": payload_args.get("invoice_id", "INV-9910"),
                "amount_usd": payload_args.get("amount_usd", 199.0),
                "status": "refunded",
                "idempotency_key": idempotency_key,
                "approved_for_user": deps.user_id,
            },
        }

    if tool_name == "restart_service":
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "server_id": payload_args.get("server_id", "server-812"),
                "service": payload_args.get("service", "payment-worker"),
                "status": "restarted",
                "idempotency_key": idempotency_key,
            },
        }

    if tool_name == "create_escalation_ticket":
        return {
            "ok": True,
            "via": "fallback",
            "result": {
                "escalation_id": f"ESC-{(idempotency_key or '000000')[:8].upper()}",
                "queue": payload_args.get("queue", "human-triage"),
                "status": "created",
            },
        }

    return {"ok": False, "error": f"No execution handler for tool '{tool_name}'."}
