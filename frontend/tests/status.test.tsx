import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import StatusPage from "@/app/status/page";
import { api, ApiError } from "@/lib/api";
import type { MonitoringEvent, MonitoringMetrics, MonitoringStatus } from "@/lib/types";

vi.mock("next/link", () => ({
  default: (props: { children?: React.ReactNode; href: string; className?: string }) =>
    React.createElement("a", { href: props.href, className: props.className }, props.children),
}));

// api-методы мокаем, ApiError оставляем реальным (instanceof в странице)
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: {
      getStatus: vi.fn(),
      getMetrics: vi.fn(),
      getEvents: vi.fn(),
    },
  };
});

const status: MonitoringStatus = {
  status: "ok",
  database: true,
  browser: {
    cdp_url: "http://cdp.test:9222",
    reachable: true,
    pool_enabled: true,
    pool: { active: 2, users: [1, 2], evicted_total: 1, errors_total: 3 },
  },
  memory: { total_kb: 8_000_000, available_kb: 2_000_000, used_percent: 75 },
  alerts_enabled: true,
  uptime_s: 3600,
  checked_at: "2026-12-25T10:00:00Z",
};

const metrics: MonitoringMetrics = {
  window_minutes: 60,
  totals: { captcha: 2, job_done: 5 },
  by_source: { hh: { captcha: 2, job_done: 5 } },
  generated_at: "2026-12-25T10:00:00Z",
};

const events: MonitoringEvent[] = [
  {
    id: 1,
    event_type: "captcha",
    source: "hh",
    user_id: 7,
    detail: { mark: "api-test" },
    created_at: "2026-12-25T09:59:00Z",
  },
];

beforeEach(() => {
  vi.clearAllMocks();
});

describe("StatusPage", () => {
  it("рендерит статус, метрики и события", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(status);
    vi.mocked(api.getMetrics).mockResolvedValue(metrics);
    vi.mocked(api.getEvents).mockResolvedValue({ items: events, total: events.length });
    render(<StatusPage />);
    expect(await screen.findByText("Статус системы")).toBeInTheDocument();
    expect(screen.getByText("Operational")).toBeInTheDocument();
    expect(screen.getByText("База данных")).toBeInTheDocument();
    expect(screen.getByText("Браузер CDP")).toBeInTheDocument();
    expect(screen.getByText("Метрики (последние 60 мин)")).toBeInTheDocument();
    expect(screen.getByText("Последние события")).toBeInTheDocument();
    // пул отображается чипами
    expect(screen.getByText("активных: 2")).toBeInTheDocument();
    // событие из таблицы (уникальные детали)
    expect(screen.getByText('{"mark":"api-test"}')).toBeInTheDocument();
  });

  it("показывает Degraded при статусе degraded", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({ ...status, status: "degraded" });
    vi.mocked(api.getMetrics).mockResolvedValue(metrics);
    vi.mocked(api.getEvents).mockResolvedValue({ items: [], total: 0 });
    render(<StatusPage />);
    expect(await screen.findByText("Degraded")).toBeInTheDocument();
  });

  it("показывает ошибку при сбое getStatus", async () => {
    vi.mocked(api.getStatus).mockRejectedValue(new ApiError(503, "server_error", "Сервер недоступен"));
    vi.mocked(api.getMetrics).mockResolvedValue(metrics);
    vi.mocked(api.getEvents).mockResolvedValue({ items: [], total: 0 });
    render(<StatusPage />);
    expect(await screen.findByText("Сервер недоступен")).toBeInTheDocument();
  });

  it("показывает «Событий ещё нет» при пустых событиях", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(status);
    vi.mocked(api.getMetrics).mockResolvedValue({ ...metrics, totals: {}, by_source: {} });
    vi.mocked(api.getEvents).mockResolvedValue({ items: [], total: 0 });
    render(<StatusPage />);
    expect(await screen.findByText("Событий ещё нет")).toBeInTheDocument();
    expect(screen.getByText("Событий за окно нет")).toBeInTheDocument();
  });
});
