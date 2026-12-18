from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import redis.asyncio as aioredis

from app.config import Settings, get_settings
from app.db import (
    ApprovalRequestRecord,
    AuditLogRecord,
    FeedbackScoreRecord,
    get_session_factory,
    utcnow,
)

logger = logging.getLogger(__name__)


@dataclass
class ApprovalItem:
    id: str
    thread_id: str
    source: str
    requested_by: str
    requester_roles: list[str]
    tool_name: str
    tool_args: dict[str, Any]
    reason: str
    idempotency_key: str
    status: str = "pending"
    decided_by: str | None = None
    decision_note: str | None = None
    created_at: str = field(default_factory=lambda: utcnow().isoformat())
    decided_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "source": self.source,
            "requested_by": self.requested_by,
            "requester_roles": self.requester_roles,
            "tool_name": self.tool_name,
            "tool_args": self.tool_args,
            "reason": self.reason,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "decided_by": self.decided_by,
            "decision_note": self.decision_note,
            "created_at": self.created_at,
            "decided_at": self.decided_at,
        }


@dataclass
class AuditItem:
    id: str
    trace_id: str
    thread_id: str
    user_id: str
    roles: list[str]
    actor_type: str
    action: str
    resource: str
    status: str
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    details: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: utcnow().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "trace_id": self.trace_id,
            "thread_id": self.thread_id,
            "user_id": self.user_id,
            "roles": self.roles,
            "actor_type": self.actor_type,
            "action": self.action,
            "resource": self.resource,
            "status": self.status,
            "cost_usd": self.cost_usd,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "details": self.details,
            "created_at": self.created_at,
        }


class RuntimeStore:
    """Handles approvals, audit logs, feedback, rate limits, budgets, and response cache.

    Persists to Postgres/Redis when available and maintains an in-memory mirror
    so tests and single-command local setups work seamlessly.
    """

    def __init__(self, settings: Settings | None = None, *, use_memory_only: bool = False) -> None:
        self._settings = settings or get_settings()
        self._use_memory_only = use_memory_only
        self._redis: aioredis.Redis | None = None
        self._approvals: dict[str, ApprovalItem] = {}
        self._approvals_by_idem: dict[str, str] = {}
        self._audits: list[AuditItem] = []
        self._feedback: list[dict[str, Any]] = []
        self._rate_buckets: dict[str, list[float]] = {}
        self._daily_tokens: dict[str, int] = {}
        self._response_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def _get_redis(self) -> aioredis.Redis | None:
        if self._use_memory_only:
            return None
        if self._redis is None:
            try:
                client = aioredis.from_url(self._settings.redis_url, decode_responses=True)
                await client.ping()
                self._redis = client
            except Exception:
                return None
        return self._redis

    # -- Rate limiting & token budgets -----------------------------------------

    async def check_rate_limit(self, user_id: str) -> tuple[bool, int]:
        limit = self._settings.default_user_rate_limit_per_min
        now = time.time()
        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                minute_key = f"rl:{user_id}:{int(now // 60)}"
                count = await redis_client.incr(minute_key)
                if count == 1:
                    await redis_client.expire(minute_key, 65)
                return count <= limit, max(0, limit - int(count))
            except Exception:
                pass

        bucket = [ts for ts in self._rate_buckets.get(user_id, []) if now - ts < 60.0]
        bucket.append(now)
        self._rate_buckets[user_id] = bucket
        return len(bucket) <= limit, max(0, limit - len(bucket))

    async def check_and_record_tokens(self, user_id: str, tokens: int) -> tuple[bool, int]:
        budget = self._settings.default_daily_token_budget
        day_key = datetime.now(UTC).strftime("%Y-%m-%d")
        key = f"budget:{user_id}:{day_key}"

        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                total = await redis_client.incrby(key, max(0, tokens))
                if total == tokens:
                    await redis_client.expire(key, 86400)
                return int(total) <= budget, max(0, budget - int(total))
            except Exception:
                pass

        current = self._daily_tokens.get(key, 0) + max(0, tokens)
        self._daily_tokens[key] = current
        return current <= budget, max(0, budget - current)

    # -- Role-scoped response cache --------------------------------------------

    @staticmethod
    def _cache_key(message: str, roles: list[str]) -> str:
        digest = hashlib.sha256(
            f"{'|'.join(sorted(roles))}::{message.strip().lower()}".encode()
        ).hexdigest()
        return f"resp_cache:{digest}"

    async def get_cached_response(self, message: str, roles: list[str]) -> dict[str, Any] | None:
        if self._settings.cache_ttl_seconds <= 0:
            return None
        key = self._cache_key(message, roles)
        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                raw = await redis_client.get(key)
                if raw:
                    return json.loads(raw)
            except Exception:
                pass

        entry = self._response_cache.get(key)
        if entry is not None:
            expires_at, payload = entry
            if time.time() < expires_at:
                return payload
            self._response_cache.pop(key, None)
        return None

    async def set_cached_response(
        self, message: str, roles: list[str], payload: dict[str, Any]
    ) -> None:
        ttl = self._settings.cache_ttl_seconds
        if ttl <= 0:
            return
        key = self._cache_key(message, roles)
        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                await redis_client.setex(key, ttl, json.dumps(payload))
                return
            except Exception:
                pass
        self._response_cache[key] = (time.time() + ttl, payload)

    # -- Approvals (idempotent + separate approver enforcement) ----------------

    async def create_or_get_approval(
        self,
        *,
        thread_id: str,
        source: str,
        requested_by: str,
        requester_roles: list[str],
        tool_name: str,
        tool_args: dict[str, Any],
        reason: str,
        idempotency_key: str,
    ) -> ApprovalItem:
        existing_id = self._approvals_by_idem.get(idempotency_key)
        if existing_id and existing_id in self._approvals:
            return self._approvals[existing_id]

        item = ApprovalItem(
            id=f"apr-{uuid4().hex[:10]}",
            thread_id=thread_id,
            source=source,
            requested_by=requested_by,
            requester_roles=requester_roles,
            tool_name=tool_name,
            tool_args=tool_args,
            reason=reason,
            idempotency_key=idempotency_key,
        )
        self._approvals[item.id] = item
        self._approvals_by_idem[idempotency_key] = item.id

        if not self._use_memory_only:
            try:
                async with get_session_factory()() as session:
                    session.add(
                        ApprovalRequestRecord(
                            id=item.id,
                            thread_id=item.thread_id,
                            source=item.source,
                            requested_by=item.requested_by,
                            requester_roles=item.requester_roles,
                            tool_name=item.tool_name,
                            tool_args=item.tool_args,
                            reason=item.reason,
                            idempotency_key=item.idempotency_key,
                            status=item.status,
                        )
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug("Postgres approval insert skipped: %s", exc)

        return item

    def get_approval(self, approval_id: str) -> ApprovalItem | None:
        return self._approvals.get(approval_id)

    def list_approvals(self, *, status_filter: str | None = None) -> list[dict[str, Any]]:
        items = list(self._approvals.values())
        if status_filter:
            items = [i for i in items if i.status == status_filter]
        items.sort(key=lambda i: i.created_at, reverse=True)
        return [i.to_dict() for i in items]

    async def decide_approval(
        self,
        *,
        approval_id: str,
        approver_id: str,
        approved: bool,
        note: str = "",
        allow_self_approval: bool = False,
    ) -> ApprovalItem:
        item = self._approvals.get(approval_id)
        if item is None:
            raise KeyError(f"Approval request '{approval_id}' not found.")
        if item.status != "pending":
            raise ValueError(f"Approval request '{approval_id}' is already {item.status}.")
        if not allow_self_approval and item.requested_by == approver_id:
            raise PermissionError(
                "Separate approver required: requester cannot approve their own write action."
            )

        item.status = "approved" if approved else "rejected"
        item.decided_by = approver_id
        item.decision_note = note
        item.decided_at = utcnow().isoformat()

        if not self._use_memory_only:
            try:
                async with get_session_factory()() as session:
                    rec = await session.get(ApprovalRequestRecord, approval_id)
                    if rec is not None:
                        rec.status = item.status
                        rec.decided_by = approver_id
                        rec.decision_note = note
                        rec.decided_at = utcnow()
                        await session.commit()
            except Exception as exc:
                logger.debug("Postgres approval update skipped: %s", exc)

        return item

    # -- Audit logs & cost dashboard -------------------------------------------

    async def record_audit(
        self,
        *,
        trace_id: str,
        thread_id: str,
        user_id: str,
        roles: list[str],
        actor_type: str,
        action: str,
        resource: str = "",
        status: str = "ok",
        cost_usd: float = 0.0,
        tokens_in: int = 0,
        tokens_out: int = 0,
        details: dict[str, Any] | None = None,
    ) -> AuditItem:
        item = AuditItem(
            id=f"aud-{uuid4().hex[:10]}",
            trace_id=trace_id,
            thread_id=thread_id,
            user_id=user_id,
            roles=roles,
            actor_type=actor_type,
            action=action,
            resource=resource,
            status=status,
            cost_usd=round(cost_usd, 6),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            details=details or {},
        )
        self._audits.append(item)

        if not self._use_memory_only:
            try:
                async with get_session_factory()() as session:
                    session.add(
                        AuditLogRecord(
                            id=item.id,
                            trace_id=item.trace_id,
                            thread_id=item.thread_id,
                            user_id=item.user_id,
                            roles=item.roles,
                            actor_type=item.actor_type,
                            action=item.action,
                            resource=item.resource,
                            status=item.status,
                            cost_usd=item.cost_usd,
                            tokens_in=item.tokens_in,
                            tokens_out=item.tokens_out,
                            details_json=item.details,
                        )
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug("Postgres audit insert skipped: %s", exc)

        return item

    def list_audits(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return [a.to_dict() for a in reversed(self._audits[-limit:])]

    def cost_summary(self) -> dict[str, Any]:
        total_cost = sum(a.cost_usd for a in self._audits)
        core_cost = sum(a.cost_usd for a in self._audits if a.actor_type == "core")
        specialist_cost = sum(
            a.cost_usd for a in self._audits if a.actor_type in ("ops-agent", "research-agent")
        )
        total_tokens_in = sum(a.tokens_in for a in self._audits)
        total_tokens_out = sum(a.tokens_out for a in self._audits)
        resolved_requests = sum(1 for a in self._audits if a.action == "chat_complete")
        by_user: dict[str, dict[str, Any]] = {}
        for a in self._audits:
            bucket = by_user.setdefault(
                a.user_id,
                {"user_id": a.user_id, "cost_usd": 0.0, "tokens": 0, "requests": 0},
            )
            bucket["cost_usd"] = round(bucket["cost_usd"] + a.cost_usd, 6)
            bucket["tokens"] += a.tokens_in + a.tokens_out
            if a.action == "chat_complete":
                bucket["requests"] += 1

        return {
            "total_cost_usd": round(total_cost, 6),
            "core_cost_usd": round(core_cost, 6),
            "specialist_cost_usd": round(specialist_cost, 6),
            "cost_per_resolved_request_usd": round(
                total_cost / max(resolved_requests, 1), 6
            ),
            "resolved_requests": resolved_requests,
            "total_tokens_in": total_tokens_in,
            "total_tokens_out": total_tokens_out,
            "by_user": list(by_user.values()),
        }

    # -- Feedback scores -------------------------------------------------------

    async def record_feedback(
        self,
        *,
        trace_id: str,
        thread_id: str,
        user_id: str,
        score: float,
        comment: str = "",
    ) -> dict[str, Any]:
        entry = {
            "id": f"fb-{uuid4().hex[:10]}",
            "trace_id": trace_id,
            "thread_id": thread_id,
            "user_id": user_id,
            "score": score,
            "comment": comment,
            "created_at": utcnow().isoformat(),
        }
        self._feedback.append(entry)

        if not self._use_memory_only:
            try:
                async with get_session_factory()() as session:
                    session.add(
                        FeedbackScoreRecord(
                            id=entry["id"],
                            trace_id=trace_id,
                            thread_id=thread_id,
                            user_id=user_id,
                            score=score,
                            comment=comment,
                        )
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug("Postgres feedback insert skipped: %s", exc)

        return entry

    def list_feedback(self) -> list[dict[str, Any]]:
        return list(reversed(self._feedback))


_store: RuntimeStore | None = None


def get_store(*, use_memory_only: bool = False) -> RuntimeStore:
    global _store
    if _store is None:
        _store = RuntimeStore(use_memory_only=use_memory_only)
    return _store
