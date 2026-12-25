import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatsPanel } from "@/components/stats-panel";
import { api } from "@/lib/api";
import type { StatsSummary } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  api: { stats: vi.fn() },
  ApiError: class ApiError extends Error {},
}));

const stats: StatsSummary = {
  window_weeks: 3,
  ref: "2026-12-25",
  week_start: "2026-12-21",
  weeks: [
    { index: 0, label: "эта неделя", start: "2026-12-21", end: "2026-12-27", applications: 2, invitations: 1, rejections: 0, investigated: 3, no_response: 1 },
    { index: 1, label: "прошлая", start: "2026-12-14", end: "2026-12-20", applications: 1, invitations: 0, rejections: 1, investigated: 2, no_response: 0 },
    { index: 2, label: "2 недели назад", start: "2026-12-07", end: "2026-12-13", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
  ],
  days: [
    { date: "2026-12-21", weekday: "пн", applications: 1, invitations: 0, rejections: 0, investigated: 1, no_response: 1 },
    { date: "2026-12-22", weekday: "вт", applications: 1, invitations: 1, rejections: 0, investigated: 2, no_response: 0 },
    { date: "2026-12-23", weekday: "ср", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
    { date: "2026-12-24", weekday: "чт", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
    { date: "2026-12-25", weekday: "пт", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
    { date: "2026-12-26", weekday: "сб", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
    { date: "2026-12-27", weekday: "вс", applications: 0, invitations: 0, rejections: 0, investigated: 0, no_response: 0 },
  ],
  total_applications: 3,
};

describe("StatsPanel", () => {
  it("рендерит недельную таблицу и по-дням", async () => {
    vi.mocked(api.stats).mockResolvedValue(stats);
    render(<StatsPanel />);
    expect(await screen.findByText("Статистика")).toBeInTheDocument();
    expect(screen.getByText("Отклики")).toBeInTheDocument();
    expect(screen.getByText("Приглашения")).toBeInTheDocument();
    expect(screen.getByText("Безответа")).toBeInTheDocument();
    expect(screen.getByText("эта неделя")).toBeInTheDocument();
    expect(screen.getByText("прошлая")).toBeInTheDocument();
    expect(screen.getByText(/Окно: 3 нед\./)).toBeInTheDocument();
    expect(screen.getByText("По дням (эта неделя)")).toBeInTheDocument();
  });

  it("ошибка API → сообщение", async () => {
    vi.mocked(api.stats).mockRejectedValue(new Error("boom"));
    render(<StatsPanel />);
    expect(await screen.findByText("Не удалось загрузить статистику")).toBeInTheDocument();
  });

  it("пусто → «Нет данных»", async () => {
    vi.mocked(api.stats).mockResolvedValue({ ...stats, weeks: [], days: [] });
    render(<StatsPanel />);
    expect(await screen.findByText("Нет данных")).toBeInTheDocument();
  });
});
