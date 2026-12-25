/** Auth-aware API-клиент: Bearer-токен, refresh по 401, типизированные эндпоинты. */
import type {
  Application,
  ApplicationUpdate,
  ApplyRequest,
  ApplyResult,
  BillingSubscription,
  BillingUsage,
  BoostResult,
  Cycle,
  Dashboard,
  HHConnectRequest,
  HHConnectionView,
  HHSessionStatus,
  HHTestResult,
  Job,
  JobEvent,
  LLMSettingsUpdate,
  LLMSettingsView,
  LLMTestResult,
  MonitoringEvent,
  MonitoringMetrics,
  MonitoringStatus,
  Paginated,
  PasswordResetResponse,
  Preferences,
  PreferencesUpdate,
  ProfileUpdate,
  ProfileView,
  ResearchRow,
  ResumeHistoryEntry,
  ResumeHistoryInput,
  ResumeSlot,
  ResumeUpdate,
  SidecarStartResult,
  SidecarStatus,
  SidecarSyncResult,
  StartJobRequest,
  StatsSummary,
  SubscribeResult,
  TokenPackage,
  TokenResponse,
  TopupPayment,
  UserOut,
  Vacancy,
  VacancyUpdate,
} from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const ACCESS_KEY = "jh_access";
const REFRESH_KEY = "jh_refresh";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

// ------------------------------------------------------------- токены
export function getTokens(): { access: string | null; refresh: string | null } {
  if (typeof window === "undefined") return { access: null, refresh: null };
  return {
    access: window.localStorage.getItem(ACCESS_KEY),
    refresh: window.localStorage.getItem(REFRESH_KEY),
  };
}

export function setTokens(access: string, refresh: string): void {
  window.localStorage.setItem(ACCESS_KEY, access);
  window.localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearTokens(): void {
  window.localStorage.removeItem(ACCESS_KEY);
  window.localStorage.removeItem(REFRESH_KEY);
}

// ------------------------------------------------------------- refresh
let refreshing: Promise<boolean> | null = null;

/** Обновить сессию по refresh-токену. true — успешно, false — нет. */
export function refreshSession(): Promise<boolean> {
  const { refresh } = getTokens();
  if (!refresh) return Promise.resolve(false);
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const res = await fetch(`${API_URL}/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: refresh }),
        });
        if (!res.ok) return false;
        const data: TokenResponse = await res.json();
        setTokens(data.access_token, data.refresh_token);
        return true;
      } catch {
        return false;
      } finally {
        refreshing = null;
      }
    })();
  }
  return refreshing;
}

// ------------------------------------------------------------- fetch
async function doFetch<T>(path: string, init: RequestInit, retried = false): Promise<T> {
  const { access } = getTokens();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (access) headers.Authorization = `Bearer ${access}`;

  const res = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });

  if (res.status === 401 && !retried) {
    const ok = await refreshSession();
    if (ok) return doFetch<T>(path, init, true);
  }

  if (!res.ok) {
    let body: { error?: { code?: string; message?: string; details?: unknown } } | null = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    const err = body?.error;
    throw new ApiError(
      res.status,
      err?.code ?? "unknown",
      err?.message ?? res.statusText,
      err?.details,
    );
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function apiGet<T>(path: string): Promise<T> {
  return doFetch<T>(path, { method: "GET" });
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return doFetch<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return doFetch<T>(path, {
    method: "PUT",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  return doFetch<T>(path, {
    method: "PATCH",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function apiDelete<T>(path: string): Promise<T> {
  return doFetch<T>(path, { method: "DELETE" });
}

// ------------------------------------------------------------- query string
function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------- эндпоинты
export const api = {
  // auth
  register: (email: string, password: string, consent: boolean) =>
    apiPost<TokenResponse>("/auth/register", { email, password, consent }),
  login: (email: string, password: string) =>
    apiPost<TokenResponse>("/auth/login", { email, password }),
  me: () => apiGet<UserOut>("/auth/me"),
  deleteAccount: () => apiDelete<void>("/auth/account"),
  requestPasswordReset: (email: string) =>
    apiPost<PasswordResetResponse>("/auth/password/reset/request", { email }),
  confirmPasswordReset: (token: string, password: string) =>
    apiPost<PasswordResetResponse>("/auth/password/reset/confirm", { token, password }),

  // dashboard
  dashboard: () => apiGet<Dashboard>("/dashboard"),
  stats: () => apiGet<StatsSummary>("/dashboard/stats"),

  // jobs
  startJob: (body: StartJobRequest) => apiPost<Job>("/jobs", body),
  listJobs: (limit = 50) => apiGet<Paginated<Job>>(`/jobs${qs({ limit })}`),
  getJob: (id: number) => apiGet<Job>(`/jobs/${id}`),
  retryJob: (id: number) => apiPost<Job>(`/jobs/${id}/retry`),
  jobEventsUrl: (id: number) => `${API_URL}/jobs/${id}/events`,

  // vacancies
   listVacancies: (p: {
     resume?: string;
     status?: string;
     top10?: boolean;
     relevance?: string;
     source?: string;
     q?: string;
     limit?: number;
     offset?: number;
   }) => {
     const { top10, ...rest } = p;
     return apiGet<Paginated<Vacancy>>(
       `/vacancies${qs({ ...rest, top10: top10 === undefined ? undefined : top10 ? "да" : "нет" })}`,
     );
   },
   updateVacancy: (id: string, resume: string, body: VacancyUpdate) =>
     apiPatch<Vacancy>(`/vacancies/${id}${qs({ resume })}`, body),
   applyToVacancy: (id: string, body: ApplyRequest, source?: string) =>
     apiPost<ApplyResult>(`/vacancies/${id}/apply${qs({ source })}`, body),

  // applications
  listApplications: (p: { resume?: string; status?: string; limit?: number; offset?: number }) =>
    apiGet<Paginated<Application>>(`/applications${qs(p)}`),
  updateApplication: (vacancyId: string, resume: string, body: ApplicationUpdate) =>
    apiPatch<Application>(`/applications/${vacancyId}${qs({ resume })}`, body),

  // research
  listResearch: (p: { resume?: string; limit?: number; offset?: number }) =>
    apiGet<Paginated<ResearchRow>>(`/research${qs(p)}`),

  // resumes
  listResumes: () => apiGet<{ items: ResumeSlot[] }>("/resumes"),
  updateResume: (slot: string, body: ResumeUpdate) =>
    apiPut<ResumeSlot>(`/resumes/${slot}`, body),
  resumeHistory: (slot: string) =>
    apiGet<{ slot: string; items: ResumeHistoryEntry[] }>(`/resumes/${slot}/history`),
  addResumeHistory: (slot: string, body: ResumeHistoryInput) =>
    apiPost<ResumeHistoryEntry>(`/resumes/${slot}/history`, body),
  boostResume: (slot: string) => apiPost<BoostResult>(`/resumes/${slot}/boost`),

  // settings
  getLLMSettings: () => apiGet<LLMSettingsView>("/settings/llm"),
  putLLMSettings: (body: LLMSettingsUpdate) =>
    apiPut<LLMSettingsView>("/settings/llm", body),
  deleteLLMSettings: () => apiDelete<{ ok: boolean }>("/settings/llm"),
  testLLM: (body: LLMSettingsUpdate) => apiPost<LLMTestResult>("/settings/llm/test", body),
  getPreferences: () => apiGet<Preferences>("/settings/preferences"),
  putPreferences: (body: PreferencesUpdate) =>
    apiPut<Preferences>("/settings/preferences", body),

  // profile
  getProfile: () => apiGet<ProfileView>("/profile"),
  putProfile: (body: ProfileUpdate) => apiPut<ProfileView>("/profile", body),

  // cycles
  listCycles: () => apiGet<{ items: Cycle[] }>("/cycles"),
  currentCycle: () => apiGet<Cycle>("/cycles/current"),

  // billing
  getSubscription: () => apiGet<BillingSubscription>("/billing/subscription"),
  getUsage: () => apiGet<BillingUsage>("/billing/usage"),
  getPackages: () => apiGet<{ packages: TokenPackage[] }>("/billing/packages"),
  subscribePro: () => apiPost<SubscribeResult>("/billing/subscribe"),
  topupTokens: (packageId: string) =>
    apiPost<TopupPayment>("/billing/topup", { package_id: packageId }),

  // hh.ru
  connectHH: (body: HHConnectRequest) => apiPost<HHConnectionView>("/hh/connection", body),
  getHHConnection: () => apiGet<HHConnectionView>("/hh/connection"),
  testHHConnection: () => apiPost<HHTestResult>("/hh/connection/test"),
  getSidecar: () => apiGet<SidecarStatus>("/hh/sidecar"),
  startSidecar: () => apiPost<SidecarStartResult>("/hh/sidecar"),
  stopSidecar: () => apiDelete<{ stopped: boolean }>("/hh/sidecar"),
  syncSidecar: () => apiPost<SidecarSyncResult>("/hh/sidecar/sync"),
  getHHSession: () => apiGet<HHSessionStatus>("/hh/session"),

  // monitoring (публичные, без auth)
  getStatus: () => apiGet<MonitoringStatus>("/monitoring/status"),
  getMetrics: (windowMinutes = 60) =>
    apiGet<MonitoringMetrics>(`/monitoring/metrics${qs({ window_minutes: windowMinutes })}`),
  getEvents: (limit = 50) =>
    apiGet<{ items: MonitoringEvent[]; total: number }>(`/monitoring/events${qs({ limit })}`),
};

export type { JobEvent };
