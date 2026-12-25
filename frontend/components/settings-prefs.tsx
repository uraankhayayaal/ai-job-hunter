"use client";

import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { keywordsToString, parseKeywords } from "@/lib/prefs";
import type { Preferences } from "@/lib/types";

const SOURCE_OPTIONS = [
  { key: "hh", label: "hh.ru" },
  { key: "habr", label: "habr career" },
  { key: "getmatch", label: "getmatch.ru" },
] as const;

export function SettingsPrefs() {
  const [salary, setSalary] = useState("");
  const [keywords, setKeywords] = useState("");
  const [sourceMap, setSourceMap] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .getPreferences()
      .then((p) => {
        if (!alive) return;
        setSalary(p.salary_range ?? "");
        setKeywords(keywordsToString(p.triage_keywords ?? {}));
        setSourceMap(p.sources ?? {});
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  // Backend-семантика: отсутствующий ключ = hh включён, habr/getmatch выключены.
  function isSourceOn(key: string): boolean {
    return sourceMap[key] ?? key === "hh";
  }

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const sources: Record<string, boolean> = {};
      for (const { key } of SOURCE_OPTIONS) sources[key] = isSourceOn(key);
      const p: Preferences = await api.putPreferences({
        salary_range: salary,
        triage_keywords: parseKeywords(keywords),
        sources,
      });
      setSalary(p.salary_range ?? "");
      setKeywords(keywordsToString(p.triage_keywords ?? {}));
      setSourceMap(p.sources ?? {});
      setMsg({ ok: true, text: "Сохранено" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card">
      <h2>Настройки поиска</h2>
      <div className="field">
        <label htmlFor="pref-salary">Вилка зарплаты (тыс./мес)</label>
        <input
          id="pref-salary"
          value={salary}
          onChange={(e) => setSalary(e.target.value)}
          placeholder="напр.: 250-350"
        />
      </div>
      <div className="field">
        <label htmlFor="pref-kw">Ключевые слова триажа (по слотам)</label>
        <input
          id="pref-kw"
          value={keywords}
          onChange={(e) => setKeywords(e.target.value)}
          placeholder="R1: go, k8s; R2: python, ai"
        />
      </div>
      <div className="field">
        <span className="muted">Источники</span>
        <div className="chip-row">
          {SOURCE_OPTIONS.map(({ key, label }) => (
            <label
              key={key}
              style={{ display: "inline-flex", gap: "0.4rem", alignItems: "center" }}
            >
              <input
                type="checkbox"
                checked={isSourceOn(key)}
                onChange={(e) => setSourceMap({ ...sourceMap, [key]: e.target.checked })}
              />
              {label}
            </label>
          ))}
        </div>
      </div>
      <button className="btn btn-primary" onClick={save} disabled={saving}>
        {saving ? "Сохраняем…" : "Сохранить"}
      </button>
      {msg && (
        <span className={msg.ok ? "form-ok" : "form-error"} style={{ marginLeft: "0.75rem" }}>
          {msg.text}
        </span>
      )}
    </div>
  );
}
