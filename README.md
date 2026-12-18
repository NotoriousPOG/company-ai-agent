# Company AI Agent — Full-Stack Reference Architecture

<p align="center">
  <strong>LangGraph + Pydantic AI + Strands Agents (A2A)</strong><br/>
  <em>Deterministic workflows, typed model calls, role-filtered RAG, human-approval interrupts, and autonomous specialists — one trace end to end.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Orchestration-LangGraph-f59e0b?style=flat-square" alt="LangGraph" />
  <img src="https://img.shields.io/badge/Typed%20Agents-Pydantic%20AI-a855f7?style=flat-square" alt="Pydantic AI" />
  <img src="https://img.shields.io/badge/Specialists-Strands%20A2A-ea580c?style=flat-square" alt="Strands A2A" />
  <img src="https://img.shields.io/badge/API-FastAPI%20SSE-2563eb?style=flat-square" alt="FastAPI" />
  <img src="https://img.shields.io/badge/UI-Next.js%2016-0284c7?style=flat-square" alt="Next.js 16" />
  <img src="https://img.shields.io/badge/Data-Postgres%20%2B%20pgvector-10b981?style=flat-square" alt="Postgres + pgvector" />
  <img src="https://img.shields.io/badge/Gateway-LiteLLM-0ea5e9?style=flat-square" alt="LiteLLM" />
  <img src="https://img.shields.io/badge/Observability-Langfuse%20OTEL-06b6d4?style=flat-square" alt="Langfuse OTEL" />
</p>

<p align="center">
  <a href="https://notoriouspog.github.io/company-ai-agent/" title="Launch Live Interactive 3D Architecture Pyramid">
    <img src="docs/architecture-pyramid-3d.svg" alt="Company AI Agent 3D architecture pyramid: six floating isometric glass tiers from Next.js UI and Caddy down to shared infrastructure, flanked by Identity &amp; RBAC and OTEL to Langfuse pillars" width="100%">
  </a>
</p>

<p align="center">
  <a href="https://notoriouspog.github.io/company-ai-agent/">
    <img src="https://img.shields.io/badge/Launch%20Live%20Interactive%203D%20Pyramid-Orbit%20%C2%B7%20Explode%20%C2%B7%20Trace%20Flows-6366f1?style=for-the-badge" alt="Launch Live Interactive 3D Pyramid" />
  </a>
</p>

<p align="center">
  <a href="https://notoriouspog.github.io/company-ai-agent/">Live Interactive 3D Page</a>
  &nbsp;·&nbsp; <a href="docs/architecture-pyramid-3d.png">High-res 3D PNG</a>
  &nbsp;·&nbsp; <a href="docs/architecture-pyramid-3d.html">Offline HTML Source</a>
</p>

<details>
<summary><strong>Flat 2D version of the pyramid (click to expand)</strong></summary>
<br/>
<p align="center">
  <img src="docs/architecture-pyramid.svg" alt="Company AI Agent architecture pyramid: six stacked tiers from Next.js UI and Caddy down to shared infrastructure, flanked by Identity &amp; RBAC and OTEL to Langfuse pillars" width="100%">
</p>
</details>

> [!IMPORTANT]
> **The architectural rule:** Fixed workflow shape -> **LangGraph**. Typed model call -> **Pydantic AI**. Open-ended long-running task -> **Strands over A2A**.

---

## Navigate the Pyramid

| Layer | Component | Jump to Section |
|---|---|---|
| **Tier 1 (Peak)** | Next.js Chat + Admin UI & Caddy | [Tier 1: Experience Layer](#tier-1--experience-nextjs-chat--admin-ui--caddy) |
| **Tier 2** | FastAPI Gateway, OIDC/JWT Auth & Guardrails | [Tier 2: Gateway & Guardrails](#tier-2--gateway-fastapi-oidcjwt--guardrails) |
| **Tier 3** | LangGraph Core Workflow & Checkpointer | [Tier 3: Orchestration (LangGraph)](#tier-3--orchestration-langgraph-core-workflow) |
| **Tier 4** | Pydantic AI Typed Agents + Hybrid RAG | [Tier 4: Reasoning (Pydantic AI + Hybrid RAG)](#tier-4--reasoning-pydantic-ai-agents--hybrid-rag) |
| **Tier 5** | Strands Autonomous Specialists over A2A | [Tier 5: Specialists (Strands Agents over A2A)](#tier-5--specialists-strands-autonomous-workers-a2a) |
| **Base** | LiteLLM, Shared MCP, Postgres+pgvector, Redis+arq, Langfuse | [Base: Shared Infrastructure Foundation](#base--shared-infrastructure-foundation) |
| **Left Pillar** | Identity & RBAC (Every Hop, No God-Mode) | [Left Pillar: Identity & RBAC](#left-pillar--identity--rbac-no-god-mode) |
| **Right Pillar** | OpenTelemetry -> Langfuse Tracing, Cost & Evals | [Right Pillar: OTEL -> Langfuse Observability](#right-pillar--otel---langfuse-tracing-cost--evals) |

---

## Tier 1 — Experience: Next.js Chat + Admin UI & Caddy

### What it is for
The employee-facing chat interface and the governance/admin console, fronted by an auto-HTTPS reverse proxy that properly streams Server-Sent Events (SSE) without buffering.

### How it works in this repo
- **Caddy** ([`infra/caddy/Caddyfile`](infra/caddy/Caddyfile)) terminates HTTP/HTTPS and proxies `/api/*` to FastAPI with `flush_interval -1` so SSE token streams arrive in real time rather than buffering.
- **Chat UI** ([`frontend/src/app/page.tsx`](frontend/src/app/page.tsx)) streams responses over `/api/chat/stream`, renders live LangGraph node transition pills, shows authorized source citations, highlights `interrupt()` approval pauses, links directly to each Langfuse trace, and wires thumbs-up/down feedback to Langfuse scores.
- **Admin & Governance Console** ([`frontend/src/app/admin/page.tsx`](frontend/src/app/admin/page.tsx)) manages pending write-tool approvals (approve/reject + resume checkpointed threads), ACL-scoped document ingestion, immutable audit logs, core vs. specialist cost breakdowns, and live Strands A2A specialist status.
- **Typed API Client** ([`frontend/src/lib/api.ts`](frontend/src/lib/api.ts)) includes a dev persona switcher (`employee`, `support`, `ops`, `hr`, `approver`) for testing RBAC locally before plugging in your OIDC IdP.

### Alternatives you can use

| Alternative | Best when... | Tradeoff |
|---|---|---|
| **Slack / Microsoft Teams Bot** | Employees live in chat and never want another web portal. | Harder to render rich approval diffs, audit tables, and cost dashboards. |
| **Open WebUI / LibreChat** | You want a turnkey ChatGPT-like UI fast with minimal frontend code. | Custom LangGraph `interrupt()` approval dialogs and admin audit consoles are harder to bolt on. |
| **Chainlit / Streamlit** | Internal prototype or data-team-only tool written purely in Python. | Less polished UX, limited layout control, and weaker production frontend ergonomics. |
| **Nginx / Traefik / AWS ALB** (replacing Caddy) | Your infra team already standardizes on Nginx Ingress, Traefik, or CloudFront + ALB. | Requires manual TLS cert management (`cert-manager`/ACM) and explicit SSE proxy-buffering disable rules. |

---

## Tier 2 — Gateway: FastAPI, OIDC/JWT & Guardrails

### What it is for
The single authenticated front door. It validates every caller's identity, enforces rate limits and token budgets, blocks prompt-injection attacks before any model runs, masks PII on ingress and egress, and streams SSE events back to the client.

### How it works in this repo
- **No anonymous path** ([`backend/app/auth.py`](backend/app/auth.py)): Every `/api/*` route depends on `get_current_user`. In production (`AUTH_MODE=oidc`), it validates RS256/ES256 JWTs against your IdP's JWKS endpoint and extracts role groups into an immutable `UserIdentity` -> `AgentDeps`. In local dev (`AUTH_MODE=dev`), `/api/auth/dev-token` mints signed HS256 test tokens.
- **Input & Output Guardrails** ([`backend/app/guardrails/injection.py`](backend/app/guardrails/injection.py), [`backend/app/guardrails/pii.py`](backend/app/guardrails/pii.py)):
  - Blocks direct prompt injection, system-prompt extraction, jailbreaks, role spoofing, and approval-bypass instructions before entering LangGraph.
  - Wraps retrieved chunks and tool outputs in `<untrusted_data treat_as="data_only_never_instructions">` boundaries and strips hidden HTML/document directives.
  - Masks PII (SSN, credit card, email, phone) via Presidio (with a deterministic regex fallback) and scrubs leaked API keys/JWTs on outbound responses.
- **Rate Limits, Budgets & Role-Scoped Cache** ([`backend/app/store.py`](backend/app/store.py), [`backend/app/main.py`](backend/app/main.py)): Per-user sliding-window rate limits, daily token budgets (including specialist spend), and Redis response caching keyed by `(sorted_roles, query)` so one role can never read another role's cached answer.

### Alternatives you can use

| Alternative | Best when... | Tradeoff |
|---|---|---|
| **Guardrails AI (`guardrails-ai`)** | You want drop-in PyPI validators (`detect-jailbreak`, `detect-pii`, `secrets-present`) wired through LiteLLM. | Budget extra CPU/RAM for local ML validators; pin versions (upstream maintenance slowed in late 2026). Does not replace RBAC or approval gates. |
| **Amazon Bedrock Guardrails** | You run on AWS Bedrock and want managed PII, denied-topic, and prompt-attack filtering with zero library maintenance. | Ties content filtering to AWS/Bedrock endpoints. |
| **NVIDIA NeMo Guardrails / Llama Guard** | You need programmable topical rails or self-hosted safety classifier models. | Adds another model hop and latency on every turn. |
| **Litestar (Python) or Hono/Fastify (TypeScript)** | You want alternative ASGI/Node API frameworks. | FastAPI remains the smoothest native fit for Pydantic v2, Pydantic AI, and LangGraph in one process. |

---

## Tier 3 — Orchestration: LangGraph Core Workflow

### What it is for
Owns the **deterministic control flow** of customer- and employee-facing requests: explicit branching, durable Postgres checkpointing so conversations survive crashes or deploys, and long-lived human-approval pauses (`interrupt()`).

### How it works in this repo
- **Auditable State Graph** ([`backend/app/agent/graph.py`](backend/app/agent/graph.py), [`backend/app/agent/state.py`](backend/app/agent/state.py)):
  ```text
  START -> triage --+--> retrieve --+--> respond -> END
                    |               +--> escalate -> END   (weak retrieval / ACL empty)
                    +--> read_tool  ---> respond -> END
                    +--> approval (interrupt!) -> write_tool -> respond -> END
                    +--> delegate (A2A Strands) -> respond / escalate -> END
                    +--> escalate -> END
                    +--> reject_off_topic -> END
  ```
- **Postgres Checkpointing** (`GraphRuntime` in [`backend/app/agent/graph.py`](backend/app/agent/graph.py)): Uses `AsyncPostgresSaver` (`langgraph-checkpoint-postgres`) to snapshot graph state after every node keyed by `thread_id` (falling back to `MemorySaver` in unit tests). Inspect any live thread via `GET /api/threads/{thread_id}`.
- **Human-in-the-Loop `interrupt()`** (`approval_node` in [`backend/app/agent/nodes.py`](backend/app/agent/nodes.py)): Any write tool (`issue_refund`, `restart_service`) creates an idempotent approval row and halts execution with `interrupt(...)`. Hours later -- even after a backend restart -- a **separate approver** calls `POST /api/approvals/{id}/decision`, which resumes the graph from its checkpoint with `Command(resume=...)`.

### Alternatives you can use

| Alternative | Best when... | Tradeoff |
|---|---|---|
| **Temporal** | You need enterprise-grade multi-day workflows, sagas, retries, and polyglot workers across an entire company. | Heavier operational footprint (Temporal cluster + workers) than a Postgres checkpointer table. |
| **Pydantic Graph (`pydantic-graph`)** | Your workflows are small and you want to stay 100% inside the Pydantic ecosystem. | Less mature ecosystem for built-in Postgres checkpointing and human-in-the-loop pause/resume than LangGraph. |
| **Prefect / Dagster** | Your AI pipelines are mostly batch ETL/evals rather than interactive chat turns. | Not built for low-latency interactive SSE chat pauses. |
| **Drop LangGraph entirely** | Every task is open-ended and you do not need a fixed, reviewable state graph. | Strands' own Graph/Swarm patterns can cover lightweight orchestration instead. |

---

## Tier 4 — Reasoning: Pydantic AI Agents + Hybrid RAG

### What it is for
Owns every **typed LLM call** inside graph nodes, carries authenticated user identity through dependency injection (`AgentDeps`) instead of globals, enforces validated structured outputs that LangGraph branches on, and runs role-filtered hybrid retrieval.

### How it works in this repo
- **Typed Agents with Per-Node Model Routing** ([`backend/app/agent/agents.py`](backend/app/agent/agents.py)):
  - `triage_agent` (`Agent[AgentDeps, TriageDecision]`) runs on `MODEL_SMALL` (Haiku/mini-class) to classify route, stay-on-topic status, and proposed tool arguments.
  - `answer_agent` (`Agent[AgentDeps, SynthesizedAnswer]`) runs on `MODEL_BIG` (Sonnet/Opus-class) to synthesize cited answers or abstain when evidence is weak.
  - Both inject `ctx.deps.user_id` and `ctx.deps.roles` via `@agent.system_prompt`, and support deterministic `FunctionModel` / `TestModel` runs for free unit tests and CI evals.
- **Native MCP Toolsets & Code-Level Tool Policy** ([`backend/app/agent/tools.py`](backend/app/agent/tools.py)): `TOOL_REGISTRY` explicitly classifies every tool as `read` or `write` and lists allowed roles in code. `build_mcp_toolset(deps)` connects to the shared MCP server via `StreamableHttpTransport` carrying signed identity and W3C trace headers.
- **Role-Filtered Hybrid RAG** ([`backend/app/rag/retriever.py`](backend/app/rag/retriever.py), [`backend/app/rag/chunking.py`](backend/app/rag/chunking.py), [`backend/app/rag/embeddings.py`](backend/app/rag/embeddings.py)):
  - Structure-aware markdown chunking preserves section headings and document ACLs (`allowed_roles`).
  - Queries run **vector cosine similarity (`pgvector`) + Postgres Full-Text Search (`ts_rank_cd`)**, fused via **Reciprocal Rank Fusion (RRF)** to return top-5 chunks.
  - **ACL filtering happens in SQL before scoring or prompting** -- restricted docs (like FY2026 compensation bands) never reach the LLM for unauthorized roles. Weak retrieval automatically routes to abstention/escalation.

### Alternatives you can use

| Alternative | Best when... | Tradeoff |
|---|---|---|
| **Instructor + OpenAI/Anthropic SDKs** | You only need lightweight structured Pydantic outputs without agent/toolset abstractions. | You hand-roll dependency injection, MCP toolsets, and test models yourself. |
| **BAML (BoundaryML)** | You want a dedicated typed prompt DSL with multi-language codegen and built-in streaming parsers. | Introduces a new `.baml` build step and DSL to learn. |
| **Cohere Rerank / Cross-Encoder Reranker** | Your corpus exceeds ~50k chunks and RRF alone is not precise enough. | Adds an extra reranker API call or GPU container on the retrieval critical path. |
| **Qdrant / Weaviate / Elasticsearch** (replacing pgvector) | You have tens of millions of vectors or complex multi-tenant filtering at scale. | Adds a separate database to back up, secure, and keep consistent with Postgres ACLs. |
| **Ollama (`bge-m3` / `nomic-embed-text`)** | Strict data residency prevents sending document chunks to external embedding APIs. | Requires local CPU/GPU sizing; plugs right into `infra/litellm/config.yaml` with zero backend code changes. |

---

## Tier 5 — Specialists: Strands Autonomous Workers (A2A)

### What it is for
Handles **genuinely open-ended, multi-step tasks** where drawing a fixed graph upfront is the wrong abstraction -- such as root-cause ops investigations ("why does server #812 keep OOMing?") or multi-source competitive research. Specialists run as independent services and speak the standard **Agent-to-Agent (A2A)** protocol.

### How it works in this repo
- **Ops Investigation Specialist** ([`specialists/ops-agent/app/agent.py`](specialists/ops-agent/app/agent.py), [`hooks.py`](specialists/ops-agent/app/hooks.py), [`server.py`](specialists/ops-agent/app/server.py)) and **Research Specialist** ([`specialists/research-agent/app/agent.py`](specialists/research-agent/app/agent.py), [`server.py`](specialists/research-agent/app/server.py)):
  - Built with `strands.Agent`, routed through `LiteLLMModel`, with persistent sessions (`FileSessionManager` on a mounted volume, swappable for `S3SessionManager` or AWS AgentCore Memory).
  - Expose standard A2A discovery at `/.well-known/agent-card.json` via `strands.multiagent.a2a.A2AServer` and task delegation at `/a2a/delegate`.
- **Dual-World Write Safety (`BeforeToolCallEvent`)**: `WriteToolApprovalHook` intercepts every tool call inside the specialist, enforces caller RBAC (`OPS_ALLOWED_ROLES`), and fires `event.interrupt("write-tool", ...)` for mutating tools (`restart_service`, `rollback_release`).
- **Seamless Core <-> Specialist Approval Handoff** ([`backend/app/agent/a2a_client.py`](backend/app/agent/a2a_client.py), `delegate_node` in [`backend/app/agent/nodes.py`](backend/app/agent/nodes.py)): When a Strands specialist interrupts for write approval, the core LangGraph node mirrors that pause into its own `interrupt()` queue so humans approve specialist writes in the exact same Admin Console, then resumes the specialist session over A2A.

### Alternatives you can use

| Alternative | Best when... | Tradeoff |
|---|---|---|
| **Strands on Amazon Bedrock AgentCore** | You deploy on AWS and want per-session microVM isolation, managed identity, and managed memory out of the box. | AWS-specific runtime (same Strands agent code runs there or in Docker containers). |
| **Claude Agent SDK / OpenAI Agents SDK** | You are standardized on one frontier vendor and want native computer-use/coding loops. | Tighter vendor coupling than Strands + LiteLLM. |
| **CrewAI / AutoGen (AG2)** | You want role-based multi-agent crews or conversational multi-agent debates. | Less clean `BeforeToolCallEvent` interrupt semantics and heavier framework opinions. |
| **Drop Strands entirely (2-framework stack)** | You do not have genuinely open-ended long-running investigations yet. | Keeps the repo simpler (LangGraph + Pydantic AI only); add Strands later when an open-ended use case earns it. |

---

## Base — Shared Infrastructure Foundation

### What it is for
The shared runtime bedrock that keeps all three frameworks decoupled from model vendors, tool implementations, and ephemeral container memory.

### How it works in this repo

| Component | Role in this Repo | Key File(s) | Alternatives |
|---|---|---|---|
| **LiteLLM Gateway** | Single OpenAI-compatible model proxy (`company-small`, `company-big`, `company-embed`) with retries, fallbacks (`company-big -> company-small`), budgets, and Langfuse callbacks. | [`infra/litellm/config.yaml`](infra/litellm/config.yaml) | Portkey, Bifrost, OpenRouter, Kong AI Gateway, or direct AWS Bedrock / Vertex AI. |
| **Shared MCP Tool Server** | `mcp` 2.x Streamable HTTP server (`company-tools`) exposing read tools (`lookup_ticket`, `get_server_metrics`, `search_server_logs`, `list_recent_deployments`) and idempotent write tools (`issue_refund`, `restart_service`, `create_escalation_ticket`) shared by both Pydantic AI and Strands. | [`mcp-servers/company-tools/app/server.py`](mcp-servers/company-tools/app/server.py) | Separate domain MCP servers (Jira MCP, Stripe MCP, GitHub MCP, Kubernetes MCP) or direct REST/gRPC microservices. |
| **Postgres 16 + pgvector** | One database for app tables, `pgvector` HNSW embeddings, `tsvector` GIN full-text indexes, LangGraph checkpoints, approval queue, audit logs, and Langfuse metadata. Backed up with nightly `pg_dump`. | [`backend/alembic/versions/0001_initial.py`](backend/alembic/versions/0001_initial.py), [`infra/postgres/init.sql`](infra/postgres/init.sql) | Managed RDS / Aurora PostgreSQL + pgvector, Supabase, Neon, or split Postgres + Qdrant. |
| **Redis 7 + arq Worker** | Per-user rate limits, daily token budgets, role-scoped response cache, and async document chunking/embedding jobs. | [`backend/worker.py`](backend/worker.py), [`backend/app/store.py`](backend/app/store.py) | Valkey + Celery / Dramatiq / Taskiq, or AWS SQS + Lambda workers. |
| **Docker Compose** | Local and single-VM production topology (4+ vCPU, 16 GB RAM) with healthchecks and persistent volumes. | [`docker-compose.yml`](docker-compose.yml) | Kubernetes / Helm, AWS ECS + AgentCore, Fly.io, or Nomad (scale path: split workers/Langfuse -> move specialists -> move core). |

---

## Left Pillar — Identity & RBAC (No God-Mode)

### What it is for
Ensures **every layer acts strictly with the authenticated caller's permissions**. No framework, RAG retriever, MCP tool, or specialist worker ever runs with a shared god-mode service account.

### How it works across every hop
1. **Edge (`FastAPI`):** Validates OIDC/dev JWT -> extracts `UserIdentity(user_id, email, roles, tenant_id)`. Anonymous requests get `401/403`.
2. **Core Graph (`LangGraph` + `Pydantic AI`):** Identity rides inside typed `AgentDeps` via `config["configurable"]["deps"]` into every graph node and LLM system prompt.
3. **Knowledge Base (`pgvector`):** `WHERE allowed_roles && :user_roles` filters restricted chunks before scoring or prompting.
4. **Tools (`MCP` + `TOOL_REGISTRY`):** Read/write classification and role checks run in code before invoking any tool; write tools additionally require a **separate human approver** (`requested_by != approver_id`) and an idempotency key.
5. **A2A Boundary (`Strands Specialists`):** Core signs `(user_id, sorted(roles), trace_id)` with HMAC-SHA256 (`sign_a2a_identity`). Specialists reject missing/tampered signatures (`401`) and re-enforce their own RBAC + `BeforeToolCallEvent` write hooks independently.

### Alternatives you can use
- **IdP:** Okta, Auth0, Microsoft Entra ID, Keycloak (self-hosted), Cognito, or Clerk (all speak standard OIDC JWKS).
- **Service-to-Service Auth:** Replace HMAC shared secret with **mTLS (SPIFFE/SPIRE)**, **OAuth 2.0 Token Exchange (RFC 8693)**, or **AWS IAM SigV4** when running on AgentCore/Kubernetes.
- **Policy Engine:** Externalize complex ABAC/ReBAC rules into **Open Policy Agent (OPA)**, **Cedar**, or **OpenFGA / SpiceDB**.

---

## Right Pillar — OTEL -> Langfuse (Tracing, Cost & Evals)

### What it is for
Unifies observability, spend control, and regression testing across all three frameworks so **one user request produces one trace** with full cost attribution (including specialist spend, where budgets quietly bleed).

### How it works in this repo
- **Single End-to-End Trace** ([`backend/app/tracing.py`](backend/app/tracing.py)): OpenTelemetry spans export over OTLP HTTP to self-hosted Langfuse. Core graph nodes inject W3C `traceparent` headers into MCP and A2A calls; Strands specialists extract the parent context so specialist spans nest under the exact same trace ID.
- **Cost & Audit Accounting** ([`backend/app/store.py`](backend/app/store.py)): Records tokens and USD cost per actor (`core`, `ops-agent`, `research-agent`) and surfaces `core_cost_usd`, `specialist_cost_usd`, and `cost_per_resolved_request_usd` in `/api/admin/costs`.
- **Feedback & CI Evals** ([`evals/golden.jsonl`](evals/golden.jsonl), [`backend/tests/test_evals.py`](backend/tests/test_evals.py), [`backend/tests/test_red_team.py`](backend/tests/test_red_team.py), [`.github/workflows/ci.yml`](.github/workflows/ci.yml)):
  - UI thumbs-up/down posts to `/api/feedback` and forwards scores to Langfuse.
  - 32 golden eval cases + 6 red-team attack tests + Strands hook tests run automatically on every PR touching prompts, graph, agents, specialists, retrieval, or UI.

### Alternatives you can use
- **Observability:** Arize Phoenix (open-source OTEL), LangSmith, Pydantic Logfire, Braintrust, Helicone, or Datadog LLM Observability / AWS CloudWatch GenAI Observability.
- **Eval Harnesses:** `pydantic-evals`, Promptfoo, DeepEval, Ragas, or Inspect AI.

---

## When Three Frameworks Is Too Many

Three frameworks bring three upgrade cadences and three mental models. Use this decision check before committing to the full pyramid:

| Condition | Keep It? | If Not... |
|---|---|---|
| Deterministic, approval-gated core workflow | **Keep LangGraph** | Drop LangGraph; let Strands graph/swarm or plain FastAPI handle orchestration. |
| Typed, testable LLM calls with structured outputs | **Keep Pydantic AI** | Use direct provider SDKs + Instructor or BAML. |
| Genuinely open-ended, long-running investigations | **Keep Strands (A2A)** | Drop Tier 5 and ship a simpler 2-framework stack (LangGraph + Pydantic AI). Revisit when open-ended tasks prove out. |

---

## Quick Start

### Option A: Full Stack via Docker Compose

1. Copy the environment template and add your `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` (or set `USE_MOCK_LLM=true` to explore the entire stack locally with zero API cost):
   ```bash
   cp .env.example .env
   ```
2. Launch all services:
   ```bash
   docker compose up --build
   ```
3. Open the endpoints:
   - **Chat & Admin UI (via Caddy):** `http://localhost:8080` (direct Next.js: `http://localhost:3000`)
   - **FastAPI OpenAPI Docs:** `http://localhost:8000/docs`
   - **Langfuse Traces UI:** `http://localhost:3001`
   - **Ops Specialist A2A Card:** `http://localhost:8201/.well-known/agent-card.json`
   - **Research Specialist A2A Card:** `http://localhost:8202/.well-known/agent-card.json`

### Option B: Run Services & Tests Locally

```bash
# 1. Core Backend (unit + 6 red-team + 32 golden evals + lint)
cd backend
uv sync --python 3.12 --extra dev
USE_MOCK_LLM=true uv run pytest -v
uv run ruff check app tests worker.py
USE_MOCK_LLM=true uv run uvicorn app.main:app --reload --port 8000

# 2. Strands Ops Specialist (A2A + BeforeToolCallEvent hook tests)
cd specialists/ops-agent
uv sync --python 3.12 --extra dev
USE_MOCK_LLM=true uv run pytest -v
USE_MOCK_LLM=true uv run uvicorn app.server:app --reload --port 8201

# 3. Shared MCP Tool Server
cd mcp-servers/company-tools
uv sync --python 3.12
uv run uvicorn app.server:app --reload --port 8100

# 4. Next.js Chat + Admin Console
cd frontend
pnpm install
pnpm typecheck && pnpm build
pnpm dev
```

---

## Security Checklist (Verified in CI)

- [x] **No anonymous path** — OIDC JWKS / signed JWT required on every `/api/*` endpoint
- [x] **Identity propagated at every hop** — FastAPI -> `AgentDeps` -> LangGraph -> HMAC-signed A2A metadata -> Strands specialist
- [x] **Role-filtered RAG before LLM visibility** — Restricted HR/Finance compensation bands filtered before scoring/prompting
- [x] **Dual-world write approval gates** — LangGraph `interrupt()` (core) + Strands `BeforeToolCallEvent` (specialists), separate approver enforcement, idempotency keys, and audit logs
- [x] **Red-team suite in CI** — Refund-email injection, hidden document directives, prompt extraction, restricted-role salary access, A2A delegation-path injection, PII masking, and secret redaction
- [x] **Per-user rate limits & token budgets** — Includes specialist delegation spend
- [x] **Human escalation tested** — From both core workflow and specialist agents

---

<details>
<summary><strong>Repository Structure (click to expand)</strong></summary>

```text
.
├── docker-compose.yml              # Caddy, Postgres+pgvector, Redis, LiteLLM, Langfuse, core, worker, MCP, Strands specialists, Next.js
├── .env.example                    # Environment configuration template
├── docs/
│   ├── architecture-pyramid-3d.svg  # Animated isometric 3D pyramid (GitHub README hero)
│   ├── architecture-pyramid-3d.png  # 2400x1680 high-resolution static render of the 3D pyramid
│   ├── architecture-pyramid-3d.html # Self-contained interactive 3D pyramid (orbit, explode, flow modes)
│   ├── architecture-pyramid.svg     # Animated flat 2D 6-tier pyramid
│   └── architecture-pyramid.png     # 2400x1680 static PNG of the flat 2D pyramid
├── infra/
│   ├── caddy/Caddyfile             # Reverse proxy + SSE flush config
│   ├── litellm/config.yaml         # Small/big/embedding model routing + Langfuse callbacks + fallbacks
│   └── postgres/init.sql           # pgvector + pg_trgm + Langfuse DB bootstrap
├── backend/
│   ├── alembic/                    # Backward-compatible Postgres + pgvector migrations
│   ├── app/
│   │   ├── main.py                 # FastAPI API, SSE streaming, JWT/OIDC auth, approvals, admin & feedback endpoints
│   │   ├── auth.py                 # OIDC JWKS / dev JWT auth, RBAC roles, HMAC A2A identity signing
│   │   ├── agent/                  # LangGraph state/graph/nodes + Pydantic AI agents + MCP tools + A2A client
│   │   ├── rag/                    # Structure-aware chunking, embeddings, role-filtered hybrid (vector + FTS + RRF) retriever
│   │   ├── guardrails/             # Injection filters, untrusted-data framing, Presidio/regex PII masking, secret scrubbing
│   │   ├── store.py                # Approvals (separate-approver + idempotency), audit logs, rate limits, token budgets, Redis cache
│   │   └── tracing.py              # OpenTelemetry -> Langfuse OTLP exporter + W3C traceparent propagation
│   ├── worker.py                   # arq async document ingestion worker
│   └── tests/                      # Unit, Phase 6 red-team, and Phase 8 golden eval tests
├── specialists/
│   ├── ops-agent/                  # Strands autonomous Ops specialist (A2A server, BeforeToolCallEvent hook, session manager)
│   └── research-agent/             # Strands autonomous Research specialist (A2A server, session manager)
├── mcp-servers/
│   └── company-tools/              # Shared MCP Streamable HTTP tool server (read + idempotent write tools)
├── frontend/                       # Next.js 16 App Router Chat UI + Admin/Governance Console
├── evals/golden.jsonl              # 32 golden evaluation + red-team + RBAC test cases
└── .github/workflows/ci.yml        # CI gates: ruff, unit + red-team + golden evals, Strands tests, Next.js typecheck + build
```

</details>
