"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Check,
  Coins,
  Cpu,
  FilePlus2,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  apiFetch,
  ApprovalRequest,
  AuditLogItem,
  CostSummary,
  DEV_PERSONAS,
  DocumentItem,
  mintDevToken,
  SpecialistStatus,
} from "@/lib/api";

type Tab = "approvals" | "documents" | "audit" | "costs" | "specialists";

export default function AdminPage() {
  const [tab, setTab] = useState<Tab>("approvals");
  const [token, setToken] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string>("");

  const [approvals, setApprovals] = useState<ApprovalRequest[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [audits, setAudits] = useState<AuditLogItem[]>([]);
  const [costs, setCosts] = useState<CostSummary | null>(null);
  const [specialists, setSpecialists] = useState<SpecialistStatus[]>([]);

  // New document form state
  const [docTitle, setDocTitle] = useState("");
  const [docSource, setDocSource] = useState("confluence://internal/new-policy");
  const [docOwner, setDocOwner] = useState("ops@company.internal");
  const [docRoles, setDocRoles] = useState("employee,engineering,ops");
  const [docContent, setDocContent] = useState("");

  useEffect(() => {
    const adminPersona = DEV_PERSONAS.find((p) => p.id === "approver")!;
    mintDevToken(adminPersona)
      .then(setToken)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  const refreshAll = useCallback(async () => {
    if (!token) return;
    setError("");
    try {
      const [aprRes, docRes, audRes, costRes, specRes] = await Promise.all([
        apiFetch<{ approvals: ApprovalRequest[] }>("/api/approvals", token),
        apiFetch<{ documents: DocumentItem[] }>("/api/documents", token),
        apiFetch<{ audit_logs: AuditLogItem[] }>("/api/admin/audit-logs", token),
        apiFetch<CostSummary>("/api/admin/costs", token),
        apiFetch<{ specialists: SpecialistStatus[] }>("/api/admin/specialists", token),
      ]);
      setApprovals(aprRes.approvals);
      setDocuments(docRes.documents);
      setAudits(audRes.audit_logs);
      setCosts(costRes);
      setSpecialists(specRes.specialists);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [token]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  async function handleApprovalDecision(approvalId: string, approved: boolean) {
    if (!token) return;
    setError("");
    setStatusMessage("");
    try {
      const res = await apiFetch<{ resumed_response: string }>(
        `/api/approvals/${approvalId}/decision`,
        token,
        {
          method: "POST",
          body: JSON.stringify({
            approved,
            note: approved ? "Approved via Admin Console" : "Rejected via Admin Console",
          }),
        }
      );
      setStatusMessage(
        `${approved ? "Approved" : "Rejected"} ${approvalId}. Resumed graph: ${res.resumed_response}`
      );
      await refreshAll();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleIngestDocument(e: React.FormEvent) {
    e.preventDefault();
    if (!token || !docTitle.trim() || !docContent.trim()) return;
    setError("");
    try {
      await apiFetch("/api/documents", token, {
        method: "POST",
        body: JSON.stringify({
          title: docTitle.trim(),
          source: docSource.trim(),
          owner: docOwner.trim(),
          allowed_roles: docRoles
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          content: docContent.trim(),
        }),
      });
      setDocTitle("");
      setDocContent("");
      setStatusMessage("Document chunked, embedded, and indexed with ACL roles.");
      await refreshAll();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Admin & Governance Console</h1>
          <p className="text-sm text-slate-400">
            Signed in as Alex Approver (approver, admin). Separate-approver rule enforced in code.
          </p>
        </div>
        <button
          onClick={refreshAll}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800"
        >
          <RefreshCw className="h-4 w-4" />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200">
          {error}
        </div>
      )}
      {statusMessage && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-200">
          {statusMessage}
        </div>
      )}

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-3">
        {[
          { id: "approvals", label: `Approvals (${approvals.filter((a) => a.status === "pending").length})`, icon: ShieldCheck },
          { id: "documents", label: `Documents (${documents.length})`, icon: FilePlus2 },
          { id: "audit", label: `Audit Log (${audits.length})`, icon: Activity },
          { id: "costs", label: "Cost & Budgets", icon: Coins },
          { id: "specialists", label: "Strands Specialists", icon: Cpu },
        ].map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              onClick={() => setTab(item.id as Tab)}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
                active
                  ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30"
                  : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
              }`}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </button>
          );
        })}
      </div>

      {/* Approvals tab */}
      {tab === "approvals" && (
        <div className="space-y-3">
          {approvals.length === 0 ? (
            <p className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-400">
              No approval requests yet. Trigger a refund or service restart in Chat to see LangGraph
              interrupts and Strands BeforeToolCallEvent pauses appear here.
            </p>
          ) : (
            approvals.map((apr) => {
              const id = apr.id ?? apr.approval_id ?? "";
              return (
                <div
                  key={id}
                  className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/70 p-4"
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-semibold text-sky-300">
                        {apr.tool_name}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                        source: {apr.source}
                      </span>
                      <span
                        className={`rounded px-2 py-0.5 text-xs font-medium ${
                          apr.status === "pending"
                            ? "bg-amber-500/15 text-amber-300"
                            : apr.status === "approved"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-rose-500/15 text-rose-300"
                        }`}
                      >
                        {apr.status}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400">
                      Requested by <strong>{apr.requested_by}</strong> on thread{" "}
                      <code>{apr.thread_id}</code>
                    </p>
                    <p className="text-xs text-slate-300">{apr.reason}</p>
                    <pre className="mt-1 rounded bg-slate-950 p-2 font-mono text-xs text-slate-400">
                      {JSON.stringify(apr.tool_args, null, 2)}
                    </pre>
                  </div>

                  {apr.status === "pending" && (
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => handleApprovalDecision(id, true)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
                      >
                        <Check className="h-4 w-4" />
                        Approve & Resume
                      </button>
                      <button
                        onClick={() => handleApprovalDecision(id, false)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-rose-500/20 px-3 py-2 text-xs font-semibold text-rose-300 ring-1 ring-rose-500/40 hover:bg-rose-500/30"
                      >
                        <X className="h-4 w-4" />
                        Reject
                      </button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      )}

      {/* Documents tab */}
      {tab === "documents" && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          <div className="space-y-3 lg:col-span-2">
            {documents.map((d) => (
              <div
                key={d.id}
                className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 text-sm"
              >
                <div className="flex items-center justify-between">
                  <p className="font-semibold text-slate-100">{d.title}</p>
                  <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                    {d.classification} · {d.chunk_count} chunks
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  {d.source} · owner: {d.owner}
                </p>
                <div className="mt-2 flex flex-wrap gap-1">
                  {d.allowed_roles.map((r) => (
                    <span
                      key={r}
                      className="rounded bg-sky-500/10 px-2 py-0.5 text-[11px] text-sky-300"
                    >
                      {r}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>

          <form
            onSubmit={handleIngestDocument}
            className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/70 p-4"
          >
            <h2 className="text-sm font-semibold text-slate-100">Ingest ACL-Scoped Document</h2>
            <input
              value={docTitle}
              onChange={(e) => setDocTitle(e.target.value)}
              placeholder="Document Title"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
            <input
              value={docSource}
              onChange={(e) => setDocSource(e.target.value)}
              placeholder="Source URI"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
            <input
              value={docOwner}
              onChange={(e) => setDocOwner(e.target.value)}
              placeholder="Owner Email"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
            <input
              value={docRoles}
              onChange={(e) => setDocRoles(e.target.value)}
              placeholder="Allowed roles (comma-separated)"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
            <textarea
              rows={5}
              value={docContent}
              onChange={(e) => setDocContent(e.target.value)}
              placeholder="Markdown content (# headings preserved for structure-aware chunking)"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
            <button
              type="submit"
              className="w-full rounded-lg bg-sky-500 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400"
            >
              Chunk & Index
            </button>
          </form>
        </div>
      )}

      {/* Audit log tab */}
      {tab === "audit" && (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/70">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-slate-950/60 text-slate-400">
              <tr>
                <th className="px-4 py-3">Actor</th>
                <th className="px-4 py-3">Action</th>
                <th className="px-4 py-3">User / Roles</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Cost</th>
                <th className="px-4 py-3">Trace</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800 text-slate-200">
              {audits.map((a) => (
                <tr key={a.id}>
                  <td className="px-4 py-2.5 font-mono text-sky-300">{a.actor_type}</td>
                  <td className="px-4 py-2.5">{a.action}</td>
                  <td className="px-4 py-2.5">
                    {a.user_id} <span className="text-slate-500">({a.roles.join(", ")})</span>
                  </td>
                  <td className="px-4 py-2.5">{a.status}</td>
                  <td className="px-4 py-2.5 font-mono">${a.cost_usd.toFixed(5)}</td>
                  <td className="px-4 py-2.5 font-mono text-slate-400">{a.trace_id.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Costs tab */}
      {tab === "costs" && costs && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { label: "Total Spend", value: `$${costs.total_cost_usd.toFixed(5)}` },
              { label: "Core Graph Spend", value: `$${costs.core_cost_usd.toFixed(5)}` },
              { label: "Specialist A2A Spend", value: `$${costs.specialist_cost_usd.toFixed(5)}` },
              {
                label: "Cost / Resolved Request",
                value: `$${costs.cost_per_resolved_request_usd.toFixed(5)}`,
              },
            ].map((card) => (
              <div
                key={card.label}
                className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"
              >
                <p className="text-xs text-slate-400">{card.label}</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-100">{card.value}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Specialists tab */}
      {tab === "specialists" && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {specialists.map((s) => (
            <div
              key={s.specialist}
              className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 text-sm"
            >
              <div className="flex items-center justify-between">
                <p className="font-mono font-semibold text-sky-300">{s.specialist}</p>
                <span
                  className={`rounded px-2 py-0.5 text-xs ${
                    s.reachable
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-amber-500/15 text-amber-300"
                  }`}
                >
                  {s.reachable ? "A2A Online" : "Offline (Local Fallback Active)"}
                </span>
              </div>
              {s.card ? (
                <pre className="mt-3 overflow-x-auto rounded bg-slate-950 p-3 font-mono text-xs text-slate-400">
                  {JSON.stringify(s.card, null, 2)}
                </pre>
              ) : (
                <p className="mt-2 text-xs text-slate-400">{s.error}</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
