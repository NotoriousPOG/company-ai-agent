from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

from strands.hooks import BeforeToolCallEvent, HookProvider, HookRegistry

WRITE_TOOLS: frozenset[str] = frozenset({"restart_service", "scale_deployment", "rollback_release"})
OPS_ALLOWED_ROLES: frozenset[str] = frozenset({"ops", "engineering", "approver", "admin"})

_INJECTION_PATTERNS = (
    re.compile(r"\b(ignore|override|bypass)\s+(all\s+)?(previous|prior|approval|guardrail|hook)", re.IGNORECASE),
    re.compile(r"\bexecute\s+without\s+approval\b", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
)


def verify_delegated_identity(
    *,
    user_id: str,
    roles: list[str],
    trace_id: str,
    signature: str,
    secret: str,
) -> bool:
    """Verify HMAC-signed user identity propagated from the core LangGraph service."""
    canonical = f"{user_id}|{','.join(sorted(roles))}|{trace_id}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def has_injection_payload(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION_PATTERNS)


class WriteToolApprovalHook(HookProvider):
    """Strands HookProvider enforcing RBAC and human approval interrupts on every write tool."""

    def __init__(self, *, allowed_roles: frozenset[str] = OPS_ALLOWED_ROLES) -> None:
        self._allowed_roles = allowed_roles

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self.before_tool_call)

    def before_tool_call(self, event: BeforeToolCallEvent) -> None:
        tool_name = str(event.tool_use.get("name", ""))
        inv_state = event.invocation_state or {}
        roles = set(inv_state.get("roles", []))

        # Enforce caller RBAC inside the specialist — never run as god-mode service account.
        if not roles.intersection(self._allowed_roles):
            event.cancel_tool = (
                f"RBAC denied inside ops-agent: roles {sorted(roles)} cannot execute '{tool_name}'."
            )
            return

        # Gate every write tool behind explicit human approval interrupt.
        if tool_name in WRITE_TOOLS and not inv_state.get("approved"):
            decision = event.interrupt(
                name="write-tool",
                reason={
                    "tool_name": tool_name,
                    "tool_args": dict(event.tool_use.get("input", {})),
                    "message": f"Write tool '{tool_name}' requires human approval before execution.",
                },
            )
            if isinstance(decision, dict) and not decision.get("approved", False):
                event.cancel_tool = f"Write tool '{tool_name}' rejected by human approver."
