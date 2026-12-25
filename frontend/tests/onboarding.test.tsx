import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Onboarding } from "@/components/onboarding";
import { api } from "@/lib/api";
import type {
  HHConnectionView,
  LLMSettingsView,
  ProfileView,
  ResumeSlot,
} from "@/lib/types";

const replaceMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
}));

const trackMock = vi.fn();
vi.mock("@/lib/analytics", () => ({
  trackEvent: (...args: unknown[]) => trackMock(...args),
}));

vi.mock("next/link", () => ({
  default: (props: { children?: React.ReactNode; href: string; className?: string }) =>
    React.createElement("a", { href: props.href, className: props.className }, props.children),
}));

vi.mock("@/lib/api", () => ({
  api: {
    getHHConnection: vi.fn(),
    listResumes: vi.fn(),
    getPreferences: vi.fn(),
    getProfile: vi.fn(),
    getLLMSettings: vi.fn(),
    listJobs: vi.fn(),
    connectHH: vi.fn(),
    updateResume: vi.fn(),
    putPreferences: vi.fn(),
    putProfile: vi.fn(),
    putLLMSettings: vi.fn(),
    startJob: vi.fn(),
  },
  ApiError: class ApiError extends Error {},
}));

// ------------------------------------------------------------- фикстуры
function hh(connected: boolean, r1Hash = false): HHConnectionView {
  return {
    connected,
    mode: "hash",
    slots: {
      R1: { has_hash: r1Hash, title: r1Hash ? "Go dev" : "" },
      R2: { has_hash: false, title: "" },
    },
    cdp: { reachable: false, version: null, error: null },
  };
}

function resumes(items: ResumeSlot[]): { items: ResumeSlot[]; total: number; limit: number; offset: number } {
  return { items, total: items.length, limit: 50, offset: 0 };
}

const emptyProfile: ProfileView = { excluded_companies: [], resume_hashes: {} };
const noLlm: LLMSettingsView = {
  provider: "",
  base_url: null,
  model: null,
  has_key: false,
  tokens_used_today: 0,
  daily_token_limit: 0,
  deterministic: true,
  deterministic_reason: "нет ключа",
};
const emptyJobs = { items: [], total: 0, limit: 50, offset: 0 };

function stubServer(opts: {
  connected?: boolean;
  r1Hash?: boolean;
  resumeRole?: string;
  salary?: string;
  llmKey?: boolean;
  cycleJob?: boolean;
}) {
  const o = { connected: false, r1Hash: false, resumeRole: "", salary: "", llmKey: false, cycleJob: false, ...opts };
  vi.mocked(api.getHHConnection).mockResolvedValue(hh(o.connected, o.r1Hash));
  vi.mocked(api.listResumes).mockResolvedValue(
    resumes(o.resumeRole ? [{ slot: "R1", role: o.resumeRole, resume_hash: o.r1Hash ? "h" : null, keywords: null, title: "Go", visibility: null }] : []),
  );
  vi.mocked(api.getPreferences).mockResolvedValue({
    salary_range: o.salary || null,
    triage_keywords: [],
    sources: [],
  });
  vi.mocked(api.getProfile).mockResolvedValue(emptyProfile);
  vi.mocked(api.getLLMSettings).mockResolvedValue({ ...noLlm, has_key: o.llmKey, deterministic: !o.llmKey });
  vi.mocked(api.listJobs).mockResolvedValue(
    o.cycleJob
      ? { items: [{ id: 1, type: "cycle", status: "done", attempt: 1, max_attempts: 3, current_step: null, params: null, result: null, error: null, created_at: "2026-12-25T00:00:00Z", started_at: null, finished_at: null }], total: 1, limit: 50, offset: 0 }
      : emptyJobs,
  );
}

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  replaceMock.mockClear();
  trackMock.mockClear();
  window.localStorage.clear();
  vi.clearAllMocks();
});

async function load() {
  render(<Onboarding />);
  await screen.findByText("Онбординг");
}

describe("Onboarding", () => {
  it("новый пользователь → активен шаг 1 (hh.ru)", async () => {
    stubServer({});
    await load();
    expect(await screen.findByText("1. Подключите hh.ru")).toBeInTheDocument();
    // шаг 2 ещё не активен
    expect(screen.queryByText("2. Резюме и роли")).not.toBeInTheDocument();
  });

  it("hh подключён → шаг 1 помечен ✓, активен шаг 2", async () => {
    stubServer({ connected: true, r1Hash: true });
    await load();
    expect(await screen.findByText("2. Резюме и роли")).toBeInTheDocument();
    expect(screen.queryByText("1. Подключите hh.ru")).not.toBeInTheDocument();
  });

  it("все шаги кроме цикла завершены → активен шаг 6", async () => {
    window.localStorage.setItem("jh_onboarding_skipped", "[3]");
    stubServer({ connected: true, r1Hash: true, resumeRole: "Backend Go", salary: "150–250", llmKey: true });
    await load();
    expect(await screen.findByText("6. Первый цикл")).toBeInTheDocument();
  });

  it("«Пропустить» на шаге компаний → skip в localStorage + событие", async () => {
    stubServer({ connected: true, r1Hash: true, resumeRole: "Backend Go", salary: "150–250" });
    await load();
    // активен шаг 4 (индекс 3) — компании
    await screen.findByText("4. Исключённые компании");
    fireEvent.click(screen.getByRole("button", { name: "Пропустить" }));
    await waitFor(() => {
      expect(window.localStorage.getItem("jh_onboarding_skipped")).toBe("[3]");
    });
    expect(trackMock).toHaveBeenCalledWith("onboarding_step", "/onboarding/step-4");
  });

  it("запуск первого цикла → startJob + редирект в /lk", async () => {
    window.localStorage.setItem("jh_onboarding_skipped", "[3]");
    stubServer({ connected: true, r1Hash: true, resumeRole: "Backend Go", salary: "150–250", llmKey: true });
    vi.mocked(api.startJob).mockResolvedValue({ id: 1, type: "cycle", status: "queued", attempt: 1, max_attempts: 3, current_step: null, params: null, result: null, error: null, created_at: "2026-12-25T00:00:00Z", started_at: null, finished_at: null });
    await load();
    await screen.findByText("6. Первый цикл");
    fireEvent.click(screen.getByRole("button", { name: "Запустить первый цикл" }));
    await waitFor(() => {
      expect(api.startJob).toHaveBeenCalledWith({ type: "cycle", resumes: ["R1"], top: 10 });
    });
    expect(trackMock).toHaveBeenCalledWith("onboarding_complete", "/onboarding");
    expect(replaceMock).toHaveBeenCalledWith("/lk");
  });
});
