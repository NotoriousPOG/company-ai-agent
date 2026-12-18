export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const LANGFUSE_BASE = process.env.NEXT_PUBLIC_LANGFUSE_URL || "http://localhost:3001";

export interface Persona {
  id: string;
  user_id: string;
  email: string;
  name: string;
  roles: string[];
  label: string;
}

export const DEV_PERSONAS: Persona[] = [
  {
    id: "employee",
    user_id: "emma-emp",
    email: "emma@company.internal",
    name: "Emma Employee",
    roles: ["employee"],
    label: "Employee (basic RAG only)",
  },
  {
    id: "support",
    user_id: "sam-support",
    email: "sam@company.internal",
    name: "Sam Support",
    roles: ["employee", "support"],
    label: "Support Agent (tickets + refunds)",
  },
  {
    id: "ops",
    user_id: "olivia-ops",
    email: "olivia@company.internal",
    name: "Olivia SRE",
    roles: ["employee", "engineering", "ops"],
    label: "SRE / Ops (Strands ops-agent)",
  },
  {
    id: "hr",
    user_id: "hannah-hr",
    email: "hannah@company.internal",
    name: "Hannah HR",
    roles: ["employee", "hr", "finance"],
    label: "HR & Finance (comp bands)",
  },
  {
    id: "approver",
    user_id: "alex-approver",
    email: "alex@company.internal",
    name: "Alex Approver",
    roles: ["employee", "approver", "admin"],
    label: "Approver / Admin (console + approvals)",
  },
];

export interface Citation {
  document_id: string;
  title: string;
  source: string;
  section_heading?: string;
  score?: number;
}

export interface ApprovalRequest {
  id?: string;
  approval_id?: string;
  thread_id: string;
  source: string;
  requested_by: string;
  tool_name: string;
  tool_args: Record<string, unknown>;
  reason: string;
  status?: string;
  decided_by?: string | null;
  decision_note?: string | null;
  created_at?: string;
}

export interface ChatResponsePayload {
  status: "completed" | "paused_for_approval" | "blocked";
  thread_id: string;
  trace_id: string;
  answer: string;
  citations: Citation[];
  abstained: boolean;
  escalated: boolean;
  escalation_reason?: string | null;
  approval_request?: ApprovalRequest;
  events: Array<Record<string, unknown>>;
  cost_usd: number;
  cached?: boolean;
}

export interface AuditLogItem {
  id: string;
  trace_id: string;
  thread_id: string;
  user_id: string;
  roles: string[];
  actor_type: string;
  action: string;
  resource: string;
  status: string;
  cost_usd: number;
  tokens_in: number;
  tokens_out: number;
  created_at: string;
}

export interface CostSummary {
  total_cost_usd: number;
  core_cost_usd: number;
  specialist_cost_usd: number;
  cost_per_resolved_request_usd: number;
  resolved_requests: number;
  total_tokens_in: number;
  total_tokens_out: number;
  by_user: Array<{ user_id: string; cost_usd: number; tokens: number; requests: number }>;
}

export interface DocumentItem {
  id: string;
  title: string;
  source: string;
  owner: string;
  allowed_roles: string[];
  classification: string;
  status: string;
  chunk_count: number;
}

export interface SpecialistStatus {
  specialist: string;
  reachable: boolean;
  error?: string;
  card?: Record<string, unknown>;
}

export async function mintDevToken(persona: Persona): Promise<string> {
  const resp = await fetch(`${API_BASE}/api/auth/dev-token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      user_id: persona.user_id,
      email: persona.email,
      name: persona.name,
      roles: persona.roles,
    }),
  });
  if (!resp.ok) {
    throw new Error(`Auth failed (${resp.status}): ${await resp.text()}`);
  }
  const data = (await resp.json()) as { access_token: string };
  return data.access_token;
}

export async function streamChat(params: {
  token: string;
  message: string;
  threadId?: string | null;
  onNode: (ev: Record<string, unknown>) => void;
  onToken: (delta: string) => void;
  onDone: (payload: ChatResponsePayload) => void;
  onError: (err: string) => void;
}): Promise<void> {
  const resp = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${params.token}`,
    },
    body: JSON.stringify({
      message: params.message,
      thread_id: params.threadId || null,
    }),
  });

  if (!resp.ok || !resp.body) {
    params.onError(`Request failed (${resp.status}): ${await resp.text()}`);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "message";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";

    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        const rawData = line.slice(5).trim();
        if (!rawData) continue;
        try {
          const parsed = JSON.parse(rawData) as Record<string, unknown>;
          if (currentEvent === "node") {
            params.onNode(parsed);
          } else if (currentEvent === "token") {
            params.onToken(String(parsed.delta ?? ""));
          } else if (currentEvent === "done") {
            params.onDone(parsed as unknown as ChatResponsePayload);
          } else if (currentEvent === "error") {
            params.onError(String(parsed.detail ?? "Stream error"));
          }
        } catch {
          // Ignore malformed keepalive lines
        }
      }
    }
  }
}

export async function apiFetch<T>(path: string, token: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(init?.headers ?? {}),
    },
  });
  if (!resp.ok) {
    throw new Error(`${resp.status}: ${await resp.text()}`);
  }
  return (await resp.json()) as T;
}
