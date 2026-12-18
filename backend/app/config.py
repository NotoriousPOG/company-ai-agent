from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_name: str = "company-agent"
    environment: Literal["development", "staging", "production", "test"] = "development"

    # Database
    database_url: str = "postgresql+asyncpg://company_agent:change-me-in-production@localhost:5432/company_agent"
    checkpoint_database_url: str = "postgresql://company_agent:change-me-in-production@localhost:5432/company_agent"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Auth (OIDC + RBAC)
    auth_mode: Literal["dev", "oidc"] = "dev"
    jwt_dev_secret: str = "local-dev-secret-replace-in-prod-32-chars"
    oidc_issuer: str = "https://idp.example.com/"
    oidc_audience: str = "company-agent"
    oidc_jwks_url: str = ""
    oidc_groups_claim: str = "roles"

    # LiteLLM gateway
    litellm_base_url: str = "http://localhost:4000/v1"
    litellm_api_key: str = "sk-litellm-local-master-key"
    model_small: str = "company-small"
    model_big: str = "company-big"
    model_embedding: str = "company-embed"
    use_mock_llm: bool = False

    # Shared MCP server & Strands A2A specialists
    mcp_company_tools_url: str = "http://localhost:8100/mcp"
    ops_specialist_url: str = "http://localhost:8201"
    research_specialist_url: str = "http://localhost:8202"
    a2a_shared_secret: str = "local-a2a-hmac-secret-replace-in-prod"

    # Observability (Langfuse / OpenTelemetry)
    otel_exporter_otlp_endpoint: str = ""
    langfuse_host: str = "http://localhost:3001"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    # Guardrails, rate limits, budgets, caching
    enable_presidio: bool = True
    default_user_rate_limit_per_min: int = Field(default=30, ge=1)
    default_daily_token_budget: int = Field(default=250_000, ge=1_000)
    cache_ttl_seconds: int = Field(default=300, ge=0)
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:8080"]
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
