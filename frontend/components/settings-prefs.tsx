"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";

export function SettingsPrefs() {
  const [salaryRange, setSalaryRange] = useState("");
  const [keywords, setKeywords] = useState("");
  const [sources, setSources] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const p = await api.getPreferences();
      setSalaryRange(p.salary_range ?? "");
      setKeywords((p.triage_keywords ?? []).join(", "));
      setSources((p.sources ?? []).join(", "));
    } catch {
      // игнорируем: поля останутся пустыми
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function parseList(s: string): string[] {
    return s
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);
  }

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      await api.putPreferences({
        salary_range: salaryRange || undefined,
        triage_keywords: parseList(keywords),
        sources: parseList(sources),
      });
      setMsg({ ok: true, text: "Настройки процесса сохранены" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card">
      <h2>Настройки процесса</h2>
      <div className="field">
        <label htmlFor="pref-salary">Вилка зарплаты</label>
        <input id="pref-salary" value={salaryRange} onChange={(e) => setSalaryRange(e.target.value)} placeholder="150–250 тыс. ₽" />
      </div>
      <div className="field">
        <label htmlFor="pref-kw">Ключевые слова триажа</label>
        <input id="pref-kw" value={keywords} onChange={(e) => setKeywords(e.target.value)} placeholder="go, kubernetes, ai-агенты" />
        <span className="muted">через запятую</span>
      </div>
      <div className="field">
        <label htmlFor="pref-src">Источники</label>
        <input id="pref-src" value={sources} onChange={(e) => setSources(e.target.value)} placeholder="hh" />
        <span className="muted">через запятую</span>
      </div>
      <button className="btn btn-primary" onClick={save} disabled={saving} style={{ marginTop: "0.75rem" }}>
        {saving ? "Сохраняем…" : "Сохранить"}
      </button>
      {msg && <div className={msg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>{msg.text}</div>}
    </div>
  );
}
