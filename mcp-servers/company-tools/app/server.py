"""Shared MCP tool server consumed by both Pydantic AI toolsets and Strands specialists."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any

from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

mcp = MCPServer(
    name="company-tools",
    instructions="Shared read/write company operational and support tools.",
)

# In-memory fixtures & idempotency receipts (replace with ERP/K8s/Stripe connectors in production)
_TICKETS: dict[str, dict[str, Any]] = {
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

_IDEMPOTENCY_RECEIPTS: dict[str, dict[str, Any]] = {}


# -- Read-only tools -----------------------------------------------------------


@mcp.tool()
def lookup_ticket(ticket_id: str) -> dict[str, Any]:
    """Read-only: look up a support or incident ticket by ID."""
    key = ticket_id.strip().upper()
    ticket = _TICKETS.get(key)
    if not ticket:
        return {"found": False, "ticket_id": key}
    return {"found": True, **ticket}


@mcp.tool()
def get_server_metrics(server_id: str) -> dict[str, Any]:
    """Read-only: inspect CPU, memory RSS, and OOM kill counts on a production server."""
    return {
        "server_id": server_id,
        "memory_limit_mb": 4096,
        "memory_rss_mb": 3980,
        "oom_kills_6h": 4,
        "cpu_percent": 68.4,
        "top_process": "payment-worker (v2.14.0)",
        "sampled_at": datetime.now(timezone.utc).isoformat(),
    }


@mcp.tool()
def search_server_logs(server_id: str, query: str = "OOM") -> dict[str, Any]:
    """Read-only: search recent structured logs for a server."""
    return {
        "server_id": server_id,
        "query": query,
        "matches": [
            "2026-12-15T22:14:02Z kernel: Out of memory: Killed process 4120 (payment-worker) total-vm:4210MB",
            "2026-12-15T22:13:55Z payment-worker WARN unbounded invoice_pdf_cache reached 48,200 entries",
            "2026-12-15T19:04:11Z payment-worker INFO startup release=v2.14.0 pdf_cache=enabled",
        ],
    }


@mcp.tool()
def list_recent_deployments(server_id: str) -> dict[str, Any]:
    """Read-only: list recent software deployments on a server."""
    return {
        "server_id": server_id,
        "deployments": [
            {
                "release": "v2.14.0",
                "deployed_at": "2026-12-15T19:00:00Z",
                "commit": "a7c91e2",
                "summary": "Enable in-memory PDF invoice caching in payment-worker",
            },
            {
                "release": "v2.13.4",
                "deployed_at": "2026-12-12T14:22:00Z",
                "commit": "91de0b4",
                "summary": "Routine Stripe webhook retry backoff tuning",
            },
        ],
    }


# -- Write tools (gated by LangGraph interrupt + Strands BeforeToolCallEvent) --


@mcp.tool()
def issue_refund(
    invoice_id: str,
    amount_usd: float,
    reason: str,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """WRITE tool: issue a customer refund with idempotency protection."""
    idem = idempotency_key or f"refund:{invoice_id}:{amount_usd}"
    if idem in _IDEMPOTENCY_RECEIPTS:
        return {**_IDEMPOTENCY_RECEIPTS[idem], "replayed": True}

    receipt = {
        "refund_id": f"REF-{idem[:8].upper()}",
        "invoice_id": invoice_id,
        "amount_usd": amount_usd,
        "reason": reason,
        "idempotency_key": idem,
        "status": "refunded",
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
    _IDEMPOTENCY_RECEIPTS[idem] = receipt
    return receipt


@mcp.tool()
def restart_service(
    server_id: str,
    service: str,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """WRITE tool: restart a service on a target host with idempotency protection."""
    idem = idempotency_key or f"restart:{server_id}:{service}"
    if idem in _IDEMPOTENCY_RECEIPTS:
        return {**_IDEMPOTENCY_RECEIPTS[idem], "replayed": True}

    receipt = {
        "server_id": server_id,
        "service": service,
        "idempotency_key": idem,
        "status": "restarted",
        "post_restart_rss_mb": 620,
        "restarted_at": datetime.now(timezone.utc).isoformat(),
    }
    _IDEMPOTENCY_RECEIPTS[idem] = receipt
    return receipt


@mcp.tool()
def create_escalation_ticket(
    queue: str,
    summary: str,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """WRITE tool: create an escalation ticket for a human specialist team."""
    idem = idempotency_key or f"esc:{queue}:{summary[:24]}"
    if idem in _IDEMPOTENCY_RECEIPTS:
        return {**_IDEMPOTENCY_RECEIPTS[idem], "replayed": True}

    receipt = {
        "escalation_id": f"ESC-{idem[:8].upper()}",
        "queue": queue,
        "summary": summary,
        "status": "created",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _IDEMPOTENCY_RECEIPTS[idem] = receipt
    return receipt


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "service": "mcp-company-tools",
            "port": int(os.getenv("PORT", "8100")),
        }
    )


app = mcp.streamable_http_app()
