/** Типы ответов API (English keys — см. backend/app/serializers.py). */

export interface UserOut {
  id: number;
  email: string;
  role: string;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface PasswordResetResponse {
  message: string;
}

export interface ErrorBody {
  code: string;
  message: string;
  details?: unknown;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

// ------------------------------------------------------------- dashboard
export interface SourceVacancyStats {
  total: number;
  researched: number;
  applied: number;
  top10: number;
}

export interface SourceApplicationStats {
  total: number;
  invitations: number;
  rejections: number;
  conversion: number;
}

export interface Dashboard {
  vacancies: {
    total: number;
    researched: number;
    applied: number;
    top10: number;
    by_status: Record<string, number>;
    by_source: Record<string, SourceVacancyStats>;
  };
  applications: {
    total: number;
    invitations: number;
    rejections: number;
    conversion: number;
    by_source: Record<string, SourceApplicationStats>;
  };
}

export interface StatMetrics {
  applications: number;
  invitations: number;
  rejections: number;
  investigated: number;
  no_response: number;
}

export interface StatWeek extends StatMetrics {
  index: number;
  label: string;
  start: string;
  end: string;
}

export interface StatDay extends StatMetrics {
  date: string;
  weekday: string;
}

export interface StatsSummary {
  window_weeks: number;
  ref: string;
  week_start: string;
  weeks: StatWeek[];
  days: StatDay[];
  total_applications: number;
}

// ------------------------------------------------------------- jobs
export type JobStatus =
  | "queued"
  | "running"
  | "done"
  | "failed"
  | "needs_captcha";

export interface Job {
  id: number;
  type: string;
  status: JobStatus;
  attempt: number;
  max_attempts: number;
  current_step: string | null;
  params: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface StartJobRequest {
  type: "cycle";
  resumes?: string[];
  top?: number;
}

export interface JobEvent {
  id: string;
  event: string;
  data: Record<string, unknown>;
}

// ------------------------------------------------------------- vacancies
export interface Vacancy {
  source: string | null;
  id: string | null;
  resume_slot: string | null;
  found_at: string | null;
  researched_at: string | null;
  company: string | null;
  title: string | null;
  url: string | null;
  salary: string | null;
  work_format: string | null;
  relevance: string | null;
  fit_score: number | null;
  important: string | null;
  req_common: string | null;
  req_key: string | null;
  req_niche: string | null;
  status: string | null;
  top10: string | null;
  applied_at: string | null;
  reapply_not_before: string | null;
  notes: string | null;
}

export interface VacancyUpdate {
  status?: string;
  notes?: string;
  relevance?: string;
  fit_score?: number;
  top10?: string;
  important?: string;
}

export interface ApplyRequest {
  resume: string;
  letter?: string;
  hypothesis?: string;
  customization?: string;
  manual?: boolean;
}

export interface ApplyResult {
  status: string;
  application: Application;
  vacancy: Vacancy;
}

// ------------------------------------------------------------- applications
export interface Application {
  source: string | null;
  vacancy_id: string | null;
  resume_slot: string | null;
  applied_at: string | null;
  company: string | null;
  title: string | null;
  hypothesis: string | null;
  customization: string | null;
  status: string | null;
  notes: string | null;
}

export interface ApplicationUpdate {
  status?: string;
  notes?: string;
}

// ------------------------------------------------------------- research
export interface ResearchRow {
  source: string | null;
  date: string | null;
  vacancy_id: string | null;
  resume_slot: string | null;
  company: string | null;
  title: string | null;
  req_common: string | null;
  req_key: string | null;
  req_niche: string | null;
  salary: string | null;
  work_format: string | null;
  relevance: string | null;
  top10: string | null;
}

// ------------------------------------------------------------- resumes
export interface ResumeSlot {
  slot: string;
  role: string | null;
  resume_hash: string | null;
  keywords: string | null;
  title: string | null;
  visibility: string | null;
}

export interface ResumeUpdate {
  role?: string;
  resume_hash?: string;
  keywords?: string;
  title?: string;
  visibility?: string;
}

export interface ResumeHistoryEntry {
  slot: string;
  cycle: string | null;
  changed: string | null;
  hypothesis: string | null;
  impact: string | null;
  created_at: string | null;
}

export interface ResumeHistoryInput {
  cycle: string;
  changed: string;
  hypothesis?: string;
  impact?: string;
}

export interface BoostResult {
  status: string;
  slot: string;
  boosted_at: string | null;
  evidence: string | null;
}

// ------------------------------------------------------------- settings
export interface LLMSettingsView {
  provider: string;
  base_url: string | null;
  model: string | null;
  has_key: boolean;
  tokens_used_today: number;
  daily_token_limit: number;
  deterministic: boolean;
  deterministic_reason: string | null;
}

export interface LLMSettingsUpdate {
  provider?: string;
  base_url?: string;
  model?: string;
  api_key?: string;
}

export interface LLMTestResult {
  ok: boolean;
  model: string;
  error?: string;
  reply?: string;
}

export interface Preferences {
  salary_range: string | null;
  triage_keywords: Record<string, string[]>;
  sources: Record<string, boolean>;
}

export interface PreferencesUpdate {
  salary_range?: string;
  triage_keywords?: Record<string, string[]>;
  sources?: Record<string, boolean>;
}

// ------------------------------------------------------------- profile
export interface ExcludedCompany {
  name: string;
  reason?: string;
  added_at?: string;
}

export interface ProfileView {
  excluded_companies: ExcludedCompany[];
  resume_hashes: Record<string, string>;
}

export interface ProfileUpdate {
  excluded_companies?: ExcludedCompany[];
  resume_hashes?: Record<string, string>;
}

// ------------------------------------------------------------- cycles
export interface Cycle {
  id: number;
  started_at: string | null;
  ended_at: string | null;
  summary: string | null;
  metrics: Record<string, unknown> | null;
  created_at: string;
}

// ------------------------------------------------------------- hh.ru
export interface HHConnectionView {
  connected: boolean;
  mode: string;
  slots: Record<string, { has_hash: boolean; title: string }>;
  cdp: { reachable: boolean; version: string | null; error: string | null };
}

export interface HHTestResult {
  ok: boolean;
  mode: string;
  cdp: { reachable: boolean; version: string | null; error: string | null };
  slots: string[];
  errors: string[];
}

export interface HHConnectRequest {
  resumes: Record<string, { hash: string; title?: string; role?: string }>;
}

export interface SidecarStatus {
  running: boolean;
  user_id: number | null;
  cdp_port: number | null;
  vnc_port: number | null;
  started_at: string | null;
}

export interface SidecarStartResult {
  novnc_url: string;
  vnc_password: string;
  state_injected: boolean;
}

export interface SidecarSyncResult {
  saved: boolean;
  hh_session: string | null;
}

/** null — проверка невозможна (нет браузера/CDP); false — сессия истекла. */
export interface HHSessionStatus {
  logged_in: boolean | null;
  url: string;
  captcha: boolean;
  mode: string;
  error?: string;
  checked_at: string;
}

// ------------------------------------------------------------- billing
export interface BillingSubscription {
  tier: "trial" | "pro";
  trial_started_at: string | null;
  trial_ends_at: string | null;
  pro_started_at: string | null;
  pro_renews_at: string | null;
  status: string;
  active: boolean;
  /** false — режим self-host (open-core): безлимит, оплаты нет. */
  billing_enabled: boolean;
  /** null — безлимит (self-host). */
  max_resumes: number | null;
  resume_count: number;
  token_balance: number;
  pro_price_rub: number;
}

export interface BillingUsage {
  resumes: number;
  cycles: number;
  applications: number;
  llm_tokens: number;
  token_balance: number;
  /** null — безлимит (self-host). */
  max_resumes: number | null;
  active: boolean;
  /** false — режим self-host (open-core). */
  billing_enabled: boolean;
}

export interface TokenPackage {
  id: string;
  tokens: number;
  price_rub: number;
}

export interface BillingPayment {
  payment_id: string;
  amount_rub: number;
  status: string;
  confirmation_url: string | null;
}

export interface TopupPayment extends BillingPayment {
  package_id: string;
  tokens: number;
}

export type SubscribeResult =
  | { already_pro: true; subscription: BillingSubscription }
  | { already_pro?: false } & BillingPayment;

// ------------------------------------------------------------- monitoring
export interface MonitoringPoolStats {
  active: number;
  users: number[];
  evicted_total: number;
  errors_total: number;
}

export interface MonitoringBrowserStatus {
  cdp_url: string;
  reachable: boolean;
  pool_enabled: boolean;
  pool?: MonitoringPoolStats;
}

export interface MonitoringMemory {
  total_kb: number;
  available_kb: number;
  used_percent: number;
}

export interface MonitoringStatus {
  status: "ok" | "degraded";
  database: boolean;
  browser: MonitoringBrowserStatus;
  memory: MonitoringMemory;
  alerts_enabled: boolean;
  uptime_s: number;
  checked_at: string;
}

export interface MonitoringMetrics {
  window_minutes: number;
  totals: Record<string, number>;
  by_source: Record<string, Record<string, number>>;
  generated_at: string;
}

export interface MonitoringEvent {
  id: number;
  event_type: string;
  source: string | null;
  user_id: number | null;
  detail: Record<string, unknown> | null;
  created_at: string;
}
