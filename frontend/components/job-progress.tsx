"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { streamJobEvents, TERMINAL_EVENTS } from "@/lib/sse";
import { fmtTime } from "@/lib/format";
import type { Job, JobEvent } from "@/lib/types";
import { StatusBadge } from "./ui";

interface LogLine {
  time: string;
  text: string;
  kind: "step" | "ok" | "err" | "info";
}

function summarize(ev: JobEvent): { text: string; kind: LogLine["kind"] } {
  const d = ev.data ?? {};
  switch (ev.event) {
    case "created":
      return { text: "джоб создан", kind: "info" };
    case "started":
      return { text: "запуск", kind: "info" };
    case "retry":
      return { text: `повтор (попытка ${d.attempt ?? ""})`, kind: "info" };
    case "done":
      return { text: `готово · ${JSON.stringify(d.result ?? {})}`, kind: "ok" };
    case "failed":
      return { text: `ошибка · ${d.error ?? ""}`, kind: "err" };
    case "needs_captcha":
      return { text: `капча · ${d.error ?? ""}`, kind: "err" };
    default: {
      const resume = d.resume ? `[${String(d.resume)}] ` : "";
      return { text: `${resume}${ev.event}`, kind: "step" };
    }
  }
}

export function JobProgress({
  job,
  onTerminal,
}: {
  job: Job;
  onTerminal?: () => void;
}) {
  const [lines, setLines] = useState<LogLine[]>([]);
  const [terminal, setTerminal] = useState<JobEvent | null>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const firedRef = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    firedRef.current = false;
    (async () => {
      try {
        await streamJobEvents(
          job.id,
          api.jobEventsUrl(job.id),
          (ev) => {
            const s = summarize(ev);
            setLines((prev) => [...prev, { time: new Date().toISOString(), ...s }]);
            if (TERMINAL_EVENTS.has(ev.event)) {
              setTerminal(ev);
              if (!firedRef.current) {
                firedRef.current = true;
                onTerminal?.();
              }
            }
          },
          controller.signal,
        );
      } catch {
        // aborted или разрыв — молча
      }
    })();
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.id]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [lines]);

  return (
    <div>
      <div className="job-log" ref={logRef}>
        {lines.length === 0 && <span>Ожидание событий…</span>}
        {lines.map((l, i) => (
          <div key={i} className={l.kind}>
            <span className="muted">{fmtTime(l.time)}</span> {l.text}
          </div>
        ))}
      </div>
      {terminal && (
        <div style={{ marginTop: "0.75rem", display: "flex", gap: "0.75rem", alignItems: "center" }}>
          <StatusBadge status={terminal.event} />
          {terminal.event === "needs_captcha" && (
            <Link href="/lk/settings" className="btn btn-sm">
              Открыть noVNC и решить капчу
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
