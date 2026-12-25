"use client";

import { relevanceClass, statusClass } from "@/lib/format";

export function StatusBadge({ status }: { status: string | null | undefined }) {
  return <span className={`badge ${statusClass(status)}`.trim()}>{status || "—"}</span>;
}

export function RelevanceBadge({ relevance }: { relevance: string | null | undefined }) {
  return <span className={`badge ${relevanceClass(relevance)}`.trim()}>{relevance || "—"}</span>;
}

export function SourceBadge({ source }: { source: string | null | undefined }) {
  const s = source || "hh";
  const cls = s === "habr" ? "badge-accent" : s === "getmatch" ? "badge-info" : "";
  return <span className={`badge ${cls}`.trim()}>{s}</span>;
}

export function Loading({ text = "Загрузка…" }: { text?: string }) {
  return (
    <div className="loading-block">
      <span className="spinner" /> {text}
    </div>
  );
}

export function Empty({ text = "Пусто" }: { text?: string }) {
  return <div className="empty">{text}</div>;
}
