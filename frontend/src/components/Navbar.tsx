"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ShieldCheck, MessageSquare, LayoutDashboard } from "lucide-react";

export function Navbar() {
  const pathname = usePathname();
  const isAdmin = pathname.startsWith("/admin");

  return (
    <header className="sticky top-0 z-30 border-b border-slate-800 bg-slate-950/90 backdrop-blur">
      <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-3 sm:px-6 lg:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 ring-1 ring-sky-500/30">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-semibold tracking-tight text-slate-100">Company AI Agent</p>
            <p className="text-xs text-slate-400">LangGraph + Pydantic AI + Strands A2A</p>
          </div>
        </div>

        <nav className="flex items-center gap-2">
          <Link
            href="/"
            className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
              !isAdmin
                ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30"
                : "text-slate-300 hover:bg-slate-800"
            }`}
          >
            <MessageSquare className="h-4 w-4" />
            Chat
          </Link>
          <Link
            href="/admin"
            className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
              isAdmin
                ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30"
                : "text-slate-300 hover:bg-slate-800"
            }`}
          >
            <LayoutDashboard className="h-4 w-4" />
            Admin Console
          </Link>
        </nav>
      </div>
    </header>
  );
}
