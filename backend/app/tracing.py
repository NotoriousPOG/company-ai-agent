from __future__ import annotations

import base64
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import httpx
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_configured = False

# Approximate USD per 1M tokens for internal cost dashboards when LiteLLM headers are absent.
MODEL_COST_PER_1M: dict[str, tuple[float, float]] = {
    "company-small": (0.80, 4.00),
    "company-big": (3.00, 15.00),
    "company-embed": (0.02, 0.00),
    "mock": (0.00, 0.00),
}


def setup_tracing(service_name: str = "company-agent-core", settings: Settings | None = None) -> None:
    """Configure OpenTelemetry tracing exporting spans to self-hosted Langfuse via OTLP."""
    global _configured
    if _configured:
        return

    cfg = settings or get_settings()
    resource = Resource.create(
        {
            "service.name": service_name,
            "deployment.environment": cfg.environment,
        }
    )
    provider = TracerProvider(resource=resource)

    if cfg.otel_exporter_otlp_endpoint:
        headers: dict[str, str] = {}
        if cfg.langfuse_public_key and cfg.langfuse_secret_key:
            raw = f"{cfg.langfuse_public_key}:{cfg.langfuse_secret_key}".encode()
            headers["Authorization"] = f"Basic {base64.b64encode(raw).decode('ascii')}"
        exporter = OTLPSpanExporter(
            endpoint=f"{cfg.otel_exporter_otlp_endpoint.rstrip('/')}/v1/traces",
            headers=headers,
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)
    _configured = True


def get_tracer(name: str = "company_agent") -> trace.Tracer:
    return trace.get_tracer(name)


def current_trace_id() -> str:
    """Return the active OpenTelemetry trace ID (32-hex) or generate a fallback trace ID."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span is not None else None
    if ctx is not None and ctx.is_valid:
        return format(ctx.trace_id, "032x")
    return uuid4().hex


def propagation_headers() -> dict[str, str]:
    """Build W3C traceparent / tracestate headers for core -> Strands A2A propagation."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier


@contextmanager
def traced_span(
    name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[trace.Span]:
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value if isinstance(value, (str, int, float, bool)) else str(value))
        yield span


def estimate_cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    in_rate, out_rate = MODEL_COST_PER_1M.get(model, (1.0, 4.0))
    return round((tokens_in / 1_000_000) * in_rate + (tokens_out / 1_000_000) * out_rate, 6)


async def submit_langfuse_score(
    *,
    trace_id: str,
    name: str,
    value: float,
    comment: str | None = None,
    settings: Settings | None = None,
) -> bool:
    """Forward user feedback scores to self-hosted Langfuse."""
    cfg = settings or get_settings()
    if not (cfg.langfuse_host and cfg.langfuse_public_key and cfg.langfuse_secret_key):
        return False
    url = f"{cfg.langfuse_host.rstrip('/')}/api/public/scores"
    payload = {
        "traceId": trace_id,
        "name": name,
        "value": value,
        "comment": comment or "",
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                url,
                json=payload,
                auth=(cfg.langfuse_public_key, cfg.langfuse_secret_key),
            )
            return resp.status_code < 300
    except httpx.HTTPError as exc:
        logger.warning("Failed to submit Langfuse score: %s", exc)
        return False
