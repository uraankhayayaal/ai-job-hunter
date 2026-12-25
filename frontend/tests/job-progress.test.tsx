import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { JobProgress } from "@/components/job-progress";
import { streamJobEvents } from "@/lib/sse";
import type { Job, JobEvent } from "@/lib/types";

vi.mock("@/lib/sse", () => ({
  streamJobEvents: vi.fn(),
  TERMINAL_EVENTS: new Set(["done", "failed", "needs_captcha"]),
}));

vi.mock("@/lib/api", () => ({
  api: { jobEventsUrl: (id: number) => `http://api/jobs/${id}/events` },
}));

vi.mock("next/link", () => ({
  default: (props: { children?: React.ReactNode; href: string; className?: string }) =>
    React.createElement("a", { href: props.href, className: props.className }, props.children),
}));

const job: Job = {
  id: 1,
  type: "cycle",
  status: "running",
  attempt: 1,
  max_attempts: 3,
  current_step: null,
  params: null,
  result: null,
  error: null,
  created_at: "2026-12-24T10:00:00Z",
  started_at: "2026-12-24T10:00:01Z",
  finished_at: null,
};

function emit(events: JobEvent[]) {
  vi.mocked(streamJobEvents).mockImplementation(
    async (_id, _url, onEvent) => {
      for (const ev of events) onEvent(ev);
    },
  );
}

describe("JobProgress", () => {
  it("рендерит лог событий и терминальный бейдж, вызывает onTerminal один раз", async () => {
    emit([
      { id: "1", event: "created", data: {} },
      { id: "2", event: "search", data: { resume: "R1" } },
      { id: "3", event: "done", data: { result: { ok: true } } },
    ]);
    const onTerminal = vi.fn();
    render(<JobProgress job={job} onTerminal={onTerminal} />);
    expect(await screen.findByText("джоб создан")).toBeInTheDocument();
    expect(await screen.findByText("[R1] search")).toBeInTheDocument();
    await screen.findByText(/готово/);
    expect(onTerminal).toHaveBeenCalledTimes(1);
    expect(screen.getByText("done")).toHaveClass("badge-success");
  });

  it("needs_captcha → бейдж + ссылка на noVNC", async () => {
    emit([
      { id: "1", event: "started", data: {} },
      { id: "2", event: "needs_captcha", data: { error: "капча на hh.ru" } },
    ]);
    render(<JobProgress job={job} />);
    await screen.findByText(/капча · капча на hh\.ru/);
    expect(screen.getByText("needs_captcha")).toHaveClass("badge-danger");
    expect(screen.getByRole("link", { name: /noVNC/i })).toHaveAttribute("href", "/lk/settings");
  });

  it("до событий — «Ожидание событий…»", async () => {
    vi.mocked(streamJobEvents).mockImplementation(async () => {
      // события не приходят
    });
    render(<JobProgress job={job} />);
    expect(screen.getByText("Ожидание событий…")).toBeInTheDocument();
  });
});
