from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.config import Settings, get_settings

security_scheme = HTTPBearer(auto_error=True)

VALID_ROLES = frozenset(
    {"employee", "support", "engineering", "ops", "finance", "hr", "approver", "admin"}
)


@dataclass(frozen=True)
class UserIdentity:
    """Authenticated user identity originating from FastAPI JWT/OIDC validation."""

    user_id: str
    email: str
    name: str
    roles: tuple[str, ...]
    tenant_id: str = "default"

    def has_role(self, role: str) -> bool:
        return role in self.roles or "admin" in self.roles

    def has_any_role(self, allowed_roles: set[str] | frozenset[str] | list[str]) -> bool:
        if "admin" in self.roles:
            return True
        if "*" in allowed_roles or "employee" in allowed_roles and len(self.roles) > 0:
            if "*" in allowed_roles:
                return True
        return bool(set(self.roles).intersection(allowed_roles))


@dataclass
class AgentDeps:
    """Typed Pydantic AI dependency injection container carried through every graph node.

    Identity originates at FastAPI and rides in AgentDeps — never globals, never god-mode.
    """

    user: UserIdentity
    thread_id: str
    trace_id: str
    request_id: str
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def user_id(self) -> str:
        return self.user.user_id

    @property
    def roles(self) -> list[str]:
        return list(self.user.roles)


_jwks_clients: dict[str, PyJWKClient] = {}


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    if jwks_url not in _jwks_clients:
        _jwks_clients[jwks_url] = PyJWKClient(jwks_url, cache_keys=True)
    return _jwks_clients[jwks_url]


def mint_dev_token(
    *,
    user_id: str,
    email: str,
    name: str,
    roles: list[str],
    tenant_id: str = "default",
    expires_minutes: int = 480,
    settings: Settings | None = None,
) -> str:
    """Mint a signed HS256 JWT for local development and tests (disabled in OIDC prod mode)."""
    cfg = settings or get_settings()
    if cfg.auth_mode != "dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dev token minting is disabled when AUTH_MODE=oidc.",
        )
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "email": email,
        "name": name,
        cfg.oidc_groups_claim: roles,
        "tenant_id": tenant_id,
        "iss": "company-agent-dev",
        "aud": cfg.oidc_audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, cfg.jwt_dev_secret, algorithm="HS256")


def verify_bearer_token(token: str, settings: Settings | None = None) -> UserIdentity:
    """Verify JWT (OIDC JWKS in prod/staging, HS256 in dev) and extract typed UserIdentity."""
    cfg = settings or get_settings()
    try:
        if cfg.auth_mode == "oidc":
            if not cfg.oidc_jwks_url:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="OIDC_JWKS_URL must be configured when AUTH_MODE=oidc.",
                )
            signing_key = _get_jwks_client(cfg.oidc_jwks_url).get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=cfg.oidc_audience,
                issuer=cfg.oidc_issuer or None,
            )
        else:
            claims = jwt.decode(
                token,
                cfg.jwt_dev_secret,
                algorithms=["HS256"],
                audience=cfg.oidc_audience,
            )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid authentication token: {exc}",
        ) from exc

    user_id = str(claims.get("sub") or "").strip()
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required 'sub' claim.",
        )

    raw_roles = claims.get(cfg.oidc_groups_claim, [])
    if isinstance(raw_roles, str):
        raw_roles = [r.strip() for r in raw_roles.split(",") if r.strip()]
    roles = tuple(sorted({str(r).lower() for r in raw_roles if str(r).lower() in VALID_ROLES}))
    if not roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User has no authorized company roles assigned.",
        )

    return UserIdentity(
        user_id=user_id,
        email=str(claims.get("email") or f"{user_id}@company.internal"),
        name=str(claims.get("name") or user_id),
        roles=roles,
        tenant_id=str(claims.get("tenant_id") or "default"),
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    settings: Settings = Depends(get_settings),
) -> UserIdentity:
    """FastAPI dependency enforcing authenticated access on every endpoint (no anonymous path)."""
    return verify_bearer_token(credentials.credentials, settings=settings)


def require_roles(*required: str):
    """FastAPI dependency factory enforcing RBAC roles on admin or approval endpoints."""

    async def _check(user: UserIdentity = Depends(get_current_user)) -> UserIdentity:
        if not user.has_any_role(set(required)):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles: {', '.join(required)}.",
            )
        return user

    return _check


def sign_a2a_identity(
    *,
    user_id: str,
    roles: list[str],
    trace_id: str,
    secret: str,
) -> str:
    """HMAC signature binding delegated identity metadata across the A2A boundary."""
    canonical = f"{user_id}|{','.join(sorted(roles))}|{trace_id}".encode()
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_a2a_identity(
    *,
    user_id: str,
    roles: list[str],
    trace_id: str,
    signature: str,
    secret: str,
) -> bool:
    expected = sign_a2a_identity(user_id=user_id, roles=roles, trace_id=trace_id, secret=secret)
    return hmac.compare_digest(expected, signature)
