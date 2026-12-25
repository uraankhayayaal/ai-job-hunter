"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { trackEvent } from "@/lib/analytics";
import type {
  ExcludedCompany,
  HHConnectionView,
  Job,
  LLMSettingsView,
  Preferences,
  ProfileView,
  ResumeSlot,
} from "@/lib/types";

const SLOTS = ["R1", "R2"];

interface StepMeta {
  title: string;
  short: string;
  optional?: boolean;
}

const STEPS: StepMeta[] = [
  { title: "Подключите hh.ru", short: "hh.ru" },
  { title: "Резюме и роли", short: "Резюме" },
  { title: "Цели и вилка", short: "Цели" },
  { title: "Исключённые компании", short: "Компании", optional: true },
  { title: "LLM-провайдер (BYO)", short: "LLM", optional: true },
  { title: "Первый цикл", short: "Цикл" },
];

const SKIP_KEY = "jh_onboarding_skipped";

function loadSkipped(): number[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(SKIP_KEY);
    const arr = raw ? (JSON.parse(raw) as number[]) : [];
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

function saveSkipped(skipped: number[]): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(SKIP_KEY, JSON.stringify(skipped));
}

interface SlotForm {
  hash: string;
  title: string;
  role: string;
}

export function Onboarding() {
  const router = useRouter();

  const [loading, setLoading] = useState(true);
  const [active, setActive] = useState(0);
  const [skipped, setSkipped] = useState<number[]>([]);

  // server state
  const [conn, setConn] = useState<HHConnectionView | null>(null);
  const [resumes, setResumes] = useState<ResumeSlot[]>([]);
  const [prefs, setPrefs] = useState<Preferences | null>(null);
  const [profile, setProfile] = useState<ProfileView | null>(null);
  const [llm, setLlm] = useState<LLMSettingsView | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);

  // step 1: hh
  const [hhForm, setHhForm] = useState<Record<string, SlotForm>>({
    R1: { hash: "", title: "", role: "" },
    R2: { hash: "", title: "", role: "" },
  });
  const [connecting, setConnecting] = useState(false);
  const [hhMsg, setHhMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // step 2: resumes
  const [resumeForms, setResumeForms] = useState<Record<string, { role: string; title: string }>>({
    R1: { role: "", title: "" },
    R2: { role: "", title: "" },
  });
  const [savingResume, setSavingResume] = useState(false);
  const [resumeMsg, setResumeMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // step 3: goals
  const [salaryRange, setSalaryRange] = useState("");
  const [keywords, setKeywords] = useState("");
  const [savingPrefs, setSavingPrefs] = useState(false);
  const [prefsMsg, setPrefsMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // step 4: companies
  const [companies, setCompanies] = useState<ExcludedCompany[]>([]);
  const [newName, setNewName] = useState("");
  const [newReason, setNewReason] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileMsg, setProfileMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // step 5: llm
  const [provider, setProvider] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [savingLlm, setSavingLlm] = useState(false);
  const [llmMsg, setLlmMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // step 6: cycle
  const [startingCycle, setStartingCycle] = useState(false);
  const [cycleMsg, setCycleMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const refresh = useCallback(async () => {
    const results = await Promise.allSettled([
      api.getHHConnection(),
      api.listResumes(),
      api.getPreferences(),
      api.getProfile(),
      api.getLLMSettings(),
      api.listJobs(50),
    ]);
    if (results[0].status === "fulfilled") setConn(results[0].value);
    if (results[1].status === "fulfilled") setResumes(results[1].value.items ?? []);
    if (results[2].status === "fulfilled") setPrefs(results[2].value);
    if (results[3].status === "fulfilled") setProfile(results[3].value);
    if (results[4].status === "fulfilled") setLlm(results[4].value);
    if (results[5].status === "fulfilled") setJobs(results[5].value.items ?? []);
  }, []);

  useEffect(() => {
    (async () => {
      setSkipped(loadSkipped());
      await refresh();
      setLoading(false);
    })();
  }, [refresh]);

  const done = useMemo<boolean[]>(() => {
    const hhDone =
      !!conn && (conn.connected || Object.values(conn.slots).some((s) => s.has_hash));
    const resumeDone = resumes.some((r) => (r.role ?? "").trim().length > 0);
    const goalsDone =
      !!prefs &&
      ((prefs.salary_range ?? "").trim().length > 0 ||
        (prefs.triage_keywords?.length ?? 0) > 0);
    const companiesDone =
      (profile?.excluded_companies?.length ?? 0) > 0 || skipped.includes(3);
    const llmDone = !!llm && llm.has_key || skipped.includes(4);
    const cycleDone = jobs.some((j) => j.type === "cycle");
    return [hhDone, resumeDone, goalsDone, companiesDone, llmDone, cycleDone];
  }, [conn, resumes, prefs, profile, llm, jobs, skipped]);

  // initial active step = first not-done
  useEffect(() => {
    if (loading) return;
    const first = done.findIndex((d) => !d);
    setActive(first === -1 ? STEPS.length - 1 : first);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading]);

  // prefill forms from server state once loaded
  useEffect(() => {
    if (loading) return;
    setResumeForms((prev) => {
      const next = { ...prev };
      for (const r of resumes) {
        if (r.slot in next) next[r.slot] = { role: r.role ?? "", title: r.title ?? "" };
      }
      return next;
    });
    if (prefs) {
      setSalaryRange(prefs.salary_range ?? "");
      setKeywords((prefs.triage_keywords ?? []).join(", "));
    }
    if (profile) setCompanies(profile.excluded_companies ?? []);
    if (llm) {
      setProvider(llm.provider ?? "");
      setBaseUrl(llm.base_url ?? "");
      setModel(llm.model ?? "");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading]);

  function advance(from: number) {
    const next = done.slice(from + 1).findIndex((d) => !d);
    if (next === -1) {
      // no more incomplete steps ahead
      const anyLeft = done.findIndex((d) => !d);
      setActive(anyLeft === -1 ? STEPS.length - 1 : anyLeft);
    } else {
      setActive(from + 1 + next);
    }
  }

  function markSkipped(idx: number) {
    const next = Array.from(new Set([...skipped, idx]));
    setSkipped(next);
    saveSkipped(next);
    trackEvent("onboarding_step", `/onboarding/step-${idx + 1}`);
  }

  // ------------------------------------------------------------- step 1: hh
  async function doConnect() {
    setConnecting(true);
    setHhMsg(null);
    try {
      const resumesPayload: Record<string, { hash: string; title?: string; role?: string }> = {};
      for (const s of SLOTS) {
        if (hhForm[s].hash.trim()) {
          resumesPayload[s] = {
            hash: hhForm[s].hash.trim(),
            title: hhForm[s].title.trim() || undefined,
            role: hhForm[s].role.trim() || undefined,
          };
        }
      }
      if (Object.keys(resumesPayload).length === 0) {
        setHhMsg({ ok: false, text: "Укажите хотя бы один hash резюме" });
        return;
      }
      const res = await api.connectHH({ resumes: resumesPayload });
      setConn(res);
      setHhMsg({ ok: true, text: "hh.ru подключён" });
      trackEvent("onboarding_step", "/onboarding/step-1");
      await refresh();
      advance(0);
    } catch (e) {
      setHhMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось подключиться" });
    } finally {
      setConnecting(false);
    }
  }

  // ------------------------------------------------------------- step 2: resumes
  async function doSaveResumes() {
    setSavingResume(true);
    setResumeMsg(null);
    try {
      for (const s of SLOTS) {
        const f = resumeForms[s];
        if ((f.role ?? "").trim() || (f.title ?? "").trim()) {
          await api.updateResume(s, {
            role: f.role.trim() || undefined,
            title: f.title.trim() || undefined,
          });
        }
      }
      await refresh();
      setResumeMsg({ ok: true, text: "Резюме сохранены" });
      trackEvent("onboarding_step", "/onboarding/step-2");
      advance(1);
    } catch (e) {
      setResumeMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSavingResume(false);
    }
  }

  // ------------------------------------------------------------- step 3: goals
  function parseList(s: string): string[] {
    return s.split(",").map((x) => x.trim()).filter(Boolean);
  }

  async function doSavePrefs() {
    setSavingPrefs(true);
    setPrefsMsg(null);
    try {
      await api.putPreferences({
        salary_range: salaryRange.trim() || undefined,
        triage_keywords: parseList(keywords),
      });
      await refresh();
      setPrefsMsg({ ok: true, text: "Цели сохранены" });
      trackEvent("onboarding_step", "/onboarding/step-3");
      advance(2);
    } catch (e) {
      setPrefsMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSavingPrefs(false);
    }
  }

  // ------------------------------------------------------------- step 4: companies
  async function persistCompanies(list: ExcludedCompany[]) {
    setSavingProfile(true);
    setProfileMsg(null);
    try {
      const p = await api.putProfile({ excluded_companies: list });
      setProfile(p);
      setCompanies(p.excluded_companies ?? []);
      setProfileMsg({ ok: true, text: "Сохранено" });
    } catch (e) {
      setProfileMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSavingProfile(false);
    }
  }

  function addCompany() {
    if (!newName.trim()) return;
    const next = [
      ...companies,
      { name: newName.trim(), reason: newReason.trim() || undefined, added_at: new Date().toISOString() },
    ];
    setNewName("");
    setNewReason("");
    persistCompanies(next);
  }

  function removeCompany(name: string) {
    persistCompanies(companies.filter((c) => c.name !== name));
  }

  // ------------------------------------------------------------- step 5: llm
  async function doSaveLlm() {
    setSavingLlm(true);
    setLlmMsg(null);
    try {
      const v = await api.putLLMSettings({
        provider: provider.trim() || undefined,
        base_url: baseUrl.trim() || undefined,
        model: model.trim() || undefined,
        api_key: apiKey.trim() || undefined,
      });
      setLlm(v);
      setApiKey("");
      setLlmMsg({ ok: true, text: "LLM сохранён" });
      trackEvent("onboarding_step", "/onboarding/step-5");
      await refresh();
      advance(4);
    } catch (e) {
      setLlmMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSavingLlm(false);
    }
  }

  // ------------------------------------------------------------- step 6: cycle
  async function doStartCycle() {
    setStartingCycle(true);
    setCycleMsg(null);
    try {
      const slotsWithHash = conn
        ? Object.keys(conn.slots).filter((s) => conn.slots[s]?.has_hash)
        : [];
      const resumesToRun = slotsWithHash.length > 0 ? slotsWithHash : ["R1"];
      await api.startJob({ type: "cycle", resumes: resumesToRun, top: 10 });
      trackEvent("onboarding_complete", "/onboarding");
      router.replace("/lk");
    } catch (e) {
      setCycleMsg({
        ok: false,
        text: e instanceof ApiError ? e.message : "Не удалось запустить цикл",
      });
      setStartingCycle(false);
    }
  }

  if (loading) {
    return (
      <div className="ob-wrap">
        <div className="ob-inner">
          <div className="loading-block">
            <span className="spinner" /> Загрузка…
          </div>
        </div>
      </div>
    );
  }

  const allDone = done.every(Boolean);
  const progress = Math.round((done.filter(Boolean).length / STEPS.length) * 100);

  return (
    <div className="ob-wrap">
      <div className="ob-inner">
        <div className="ob-head">
          <h1>Онбординг</h1>
          <p>Несколько шагов — и первый цикл запущен. Опциональные шаги можно пропустить.</p>
        </div>

        <div className="ob-progress">
          <div className="ob-progress-fill" style={{ width: `${progress}%` }} />
        </div>

        <div className="ob-steps">
          {STEPS.map((s, i) => (
            <button
              key={s.short}
              className={[
                "ob-step",
                i === active ? "active" : "",
                done[i] ? "done" : "",
                s.optional ? "optional" : "",
              ]
                .filter(Boolean)
                .join(" ")}
              onClick={() => setActive(i)}
            >
              <span className="num">{done[i] ? "✓" : i + 1}</span>
              <span className="label">{s.short}</span>
              {s.optional && <span className="opt">опц.</span>}
            </button>
          ))}
        </div>

        {allDone && (
          <div className="ob-done-banner">
            Все шаги завершены. Первый цикл запущен — следите за прогрессом в личном кабинете.
          </div>
        )}

        <div className="ob-card">
          {active === 0 && (
            <>
              <h2>1. Подключите hh.ru</h2>
              <p className="desc">
                Вставьте hash резюме из hh.ru для каждого слота. Пароли hh.ru не
                запрашиваем. Если нужен логин или капча — используйте noVNC в
                настройках после подключения.
              </p>
              <div className="form-row">
                {SLOTS.map((s) => (
                  <div key={s} className="field" style={{ flex: 1 }}>
                    <label htmlFor={`ob-hh-${s}-hash`}>{s} — hash резюме</label>
                    <input
                      id={`ob-hh-${s}-hash`}
                      value={hhForm[s].hash}
                      onChange={(e) =>
                        setHhForm((f) => ({ ...f, [s]: { ...f[s], hash: e.target.value } }))
                      }
                      placeholder="hash из hh.ru"
                    />
                    <div className="form-row" style={{ marginTop: "0.5rem" }}>
                      <input
                        value={hhForm[s].title}
                        onChange={(e) =>
                          setHhForm((f) => ({ ...f, [s]: { ...f[s], title: e.target.value } }))
                        }
                        placeholder="название"
                        aria-label={`${s} название`}
                      />
                      <input
                        value={hhForm[s].role}
                        onChange={(e) =>
                          setHhForm((f) => ({ ...f, [s]: { ...f[s], role: e.target.value } }))
                        }
                        placeholder="роль"
                        aria-label={`${s} роль`}
                      />
                    </div>
                  </div>
                ))}
              </div>
              {hhMsg && (
                <div className={hhMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
                  {hhMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn btn-primary" onClick={doConnect} disabled={connecting}>
                  {connecting ? "Подключаем…" : "Подключить и продолжить"}
                </button>
              </div>
            </>
          )}

          {active === 1 && (
            <>
              <h2>2. Резюме и роли</h2>
              <p className="desc">
                Укажите роль и название для каждого слота. Это помогает триажу
                подбирать релевантные вакансии.
              </p>
              {SLOTS.map((s) => (
                <div key={s} className="form-row" style={{ marginBottom: "0.75rem" }}>
                  <div className="field" style={{ maxWidth: "8rem" }}>
                    <label>{s}</label>
                    <input value={s} readOnly />
                  </div>
                  <div className="field" style={{ flex: 1 }}>
                    <label htmlFor={`ob-res-${s}-role`}>Роль</label>
                    <input
                      id={`ob-res-${s}-role`}
                      value={resumeForms[s].role}
                      onChange={(e) =>
                        setResumeForms((f) => ({ ...f, [s]: { ...f[s], role: e.target.value } }))
                      }
                      placeholder="Backend Go"
                    />
                  </div>
                  <div className="field" style={{ flex: 1 }}>
                    <label htmlFor={`ob-res-${s}-title`}>Название</label>
                    <input
                      id={`ob-res-${s}-title`}
                      value={resumeForms[s].title}
                      onChange={(e) =>
                        setResumeForms((f) => ({ ...f, [s]: { ...f[s], title: e.target.value } }))
                      }
                      placeholder="Разработчик Go"
                    />
                  </div>
                </div>
              ))}
              {resumeMsg && (
                <div className={resumeMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
                  {resumeMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn" onClick={() => setActive(0)}>
                  Назад
                </button>
                <span className="spacer" />
                <button
                  className="btn btn-primary"
                  onClick={doSaveResumes}
                  disabled={savingResume}
                >
                  {savingResume ? "Сохраняем…" : "Сохранить и продолжить"}
                </button>
              </div>
            </>
          )}

          {active === 2 && (
            <>
              <h2>3. Цели и вилка</h2>
              <p className="desc">
                Задайте вилку зарплаты и ключевые слова триажа. Это поможет ИИ
                отбирать релевантные вакансии.
              </p>
              <div className="field">
                <label htmlFor="ob-salary">Вилка зарплаты</label>
                <input
                  id="ob-salary"
                  value={salaryRange}
                  onChange={(e) => setSalaryRange(e.target.value)}
                  placeholder="150–250 тыс. ₽"
                />
              </div>
              <div className="field">
                <label htmlFor="ob-kw">Ключевые слова триажа</label>
                <input
                  id="ob-kw"
                  value={keywords}
                  onChange={(e) => setKeywords(e.target.value)}
                  placeholder="go, kubernetes, ai-агенты"
                />
                <span className="muted">через запятую</span>
              </div>
              {prefsMsg && (
                <div className={prefsMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
                  {prefsMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn" onClick={() => setActive(1)}>
                  Назад
                </button>
                <span className="spacer" />
                <button
                  className="btn btn-primary"
                  onClick={doSavePrefs}
                  disabled={savingPrefs}
                >
                  {savingPrefs ? "Сохраняем…" : "Сохранить и продолжить"}
                </button>
              </div>
            </>
          )}

          {active === 3 && (
            <>
              <h2>4. Исключённые компании</h2>
              <p className="desc">
                Компании, которым резюме скрыто и на которые отклики блокируются.
                Опционально — можно пропустить.
              </p>
              {companies.length === 0 ? (
                <span className="muted">Список пуст</span>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem", marginBottom: "1rem" }}>
                  {companies.map((c) => (
                    <div
                      key={c.name}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.75rem",
                        padding: "0.5rem 0.75rem",
                        background: "var(--surface)",
                        borderRadius: "8px",
                      }}
                    >
                      <div>
                        <strong>{c.name}</strong>
                        {c.reason && <span className="muted"> — {c.reason}</span>}
                      </div>
                      <button className="btn btn-sm" onClick={() => removeCompany(c.name)} disabled={savingProfile}>
                        Убрать
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <div className="form-row">
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="ob-exc-name">Компания</label>
                  <input
                    id="ob-exc-name"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder="Название"
                  />
                </div>
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="ob-exc-reason">Причина</label>
                  <input
                    id="ob-exc-reason"
                    value={newReason}
                    onChange={(e) => setNewReason(e.target.value)}
                    placeholder="необязательно"
                  />
                </div>
                <div className="field" style={{ alignSelf: "flex-end" }}>
                  <button className="btn" onClick={addCompany} disabled={savingProfile || !newName.trim()}>
                    Добавить
                  </button>
                </div>
              </div>
              {profileMsg && (
                <div className={profileMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
                  {profileMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn" onClick={() => setActive(2)}>
                  Назад
                </button>
                <span className="spacer" />
                <button className="btn" onClick={() => markSkipped(3)}>
                  Пропустить
                </button>
                <button
                  className="btn btn-primary"
                  onClick={() => advance(3)}
                  disabled={companies.length === 0}
                >
                  Продолжить
                </button>
              </div>
            </>
          )}

          {active === 4 && (
            <>
              <h2>5. LLM-провайдер (BYO)</h2>
              <p className="desc">
                Подключите свой LLM-провайдер (OpenAI-совместимый). Без ключа
                работает детерминированный режим. Опционально — можно пропустить.
              </p>
              {llm && (
                <div className="chip-row" style={{ marginBottom: "1rem" }}>
                  <span className={`badge ${llm.has_key ? "badge-success" : "badge-warning"}`}>
                    {llm.has_key ? "ключ задан" : "нет ключа"}
                  </span>
                  <span className={`badge ${llm.deterministic ? "badge-warning" : "badge-success"}`}>
                    {llm.deterministic ? "детерминированный режим" : "LLM активен"}
                  </span>
                </div>
              )}
              <div className="form-row">
                <div className="field">
                  <label htmlFor="ob-llm-provider">Провайдер</label>
                  <input
                    id="ob-llm-provider"
                    value={provider}
                    onChange={(e) => setProvider(e.target.value)}
                    placeholder="openai"
                  />
                </div>
                <div className="field">
                  <label htmlFor="ob-llm-model">Модель</label>
                  <input
                    id="ob-llm-model"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="gpt-4o-mini"
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="ob-llm-baseurl">Base URL</label>
                <input
                  id="ob-llm-baseurl"
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="https://api.openai.com/v1"
                />
              </div>
              <div className="field">
                <label htmlFor="ob-llm-key">
                  API-ключ {llm?.has_key ? "(оставьте пустым, чтобы не менять)" : ""}
                </label>
                <input
                  id="ob-llm-key"
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={llm?.has_key ? "••••••••" : "sk-…"}
                />
              </div>
              {llmMsg && (
                <div className={llmMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
                  {llmMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn" onClick={() => setActive(3)}>
                  Назад
                </button>
                <span className="spacer" />
                <button className="btn" onClick={() => markSkipped(4)}>
                  Пропустить (детерминированный)
                </button>
                <button className="btn btn-primary" onClick={doSaveLlm} disabled={savingLlm}>
                  {savingLlm ? "Сохраняем…" : "Сохранить и продолжить"}
                </button>
              </div>
            </>
          )}

          {active === 5 && (
            <>
              <h2>6. Первый цикл</h2>
              <p className="desc">
                Запустите первый цикл: поиск → триаж → топ-10. Прогресс будет виден
                в личном кабинете.
              </p>
              {cycleMsg && (
                <div className={cycleMsg.ok ? "form-ok" : "form-error"} style={{ marginBottom: "0.75rem" }}>
                  {cycleMsg.text}
                </div>
              )}
              <div className="ob-actions">
                <button className="btn" onClick={() => setActive(4)}>
                  Назад
                </button>
                <span className="spacer" />
                <button
                  className="btn btn-primary"
                  onClick={doStartCycle}
                  disabled={startingCycle}
                >
                  {startingCycle ? "Запускаем…" : "Запустить первый цикл"}
                </button>
              </div>
            </>
          )}
        </div>

        <p className="muted" style={{ textAlign: "center", marginTop: "1.25rem" }}>
          <Link href="/help">Нужна помощь?</Link> · <Link href="/tos">Условия использования</Link>
        </p>
      </div>
    </div>
  );
}
