"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { LLMSettingsView, LLMTestResult } from "@/lib/types";

export function SettingsLLM() {
  const [view, setView] = useState<LLMSettingsView | null>(null);
  const [provider, setProvider] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [test, setTest] = useState<LLMTestResult | null>(null);
  const [testing, setTesting] = useState(false);

  const load = useCallback(async () => {
    try {
      const v = await api.getLLMSettings();
      setView(v);
      setProvider(v.provider || "");
      setBaseUrl(v.base_url || "");
      setModel(v.model || "");
    } catch {
      setView(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const v = await api.putLLMSettings({
        provider: provider || undefined,
        base_url: baseUrl || undefined,
        model: model || undefined,
        api_key: apiKey || undefined,
      });
      setView(v);
      setApiKey("");
      setMsg({ ok: true, text: "Настройки LLM сохранены" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    setSaving(true);
    setMsg(null);
    try {
      await api.deleteLLMSettings();
      setView(null);
      setProvider("");
      setBaseUrl("");
      setModel("");
      setApiKey("");
      setMsg({ ok: true, text: "Настройки LLM удалены (детерминированный режим)" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось удалить" });
    } finally {
      setSaving(false);
    }
  }

  async function doTest() {
    setTesting(true);
    setTest(null);
    try {
      const res = await api.testLLM({
        provider: provider || undefined,
        base_url: baseUrl || undefined,
        model: model || undefined,
        api_key: apiKey || undefined,
      });
      setTest(res);
    } catch (e) {
      setTest({ ok: false, model: "", error: e instanceof ApiError ? e.message : "ошибка" });
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className="card">
      <h2>LLM (BYO)</h2>

      {view && (
        <div className="chip-row" style={{ marginBottom: "1rem" }}>
          <span className="badge badge-accent">{view.provider}</span>
          {view.model && <span className="badge">{view.model}</span>}
          <span className={`badge ${view.has_key ? "badge-success" : "badge-warning"}`}>
            {view.has_key ? "ключ задан" : "нет ключа"}
          </span>
          <span className={`badge ${view.deterministic ? "badge-warning" : "badge-success"}`}>
            {view.deterministic ? "детерминированный режим" : "LLM активен"}
          </span>
          <span className="badge">
            токены сегодня: {view.tokens_used_today}/{view.daily_token_limit}
          </span>
        </div>
      )}
      {view?.deterministic_reason && (
        <p className="muted" style={{ marginTop: 0, marginBottom: "1rem" }}>{view.deterministic_reason}</p>
      )}

      <div className="form-row">
        <div className="field">
          <label htmlFor="llm-provider">Провайдер</label>
          <input id="llm-provider" value={provider} onChange={(e) => setProvider(e.target.value)} placeholder="openai" />
        </div>
        <div className="field">
          <label htmlFor="llm-model">Модель</label>
          <input id="llm-model" value={model} onChange={(e) => setModel(e.target.value)} placeholder="gpt-4o-mini" />
        </div>
      </div>
      <div className="field">
        <label htmlFor="llm-baseurl">Base URL</label>
        <input id="llm-baseurl" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.openai.com/v1" />
      </div>
      <div className="field">
        <label htmlFor="llm-key">API-ключ {view?.has_key ? "(не менять, если пусто)" : ""}</label>
        <input
          id="llm-key"
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder={view?.has_key ? "•••••••• (оставить пустым, чтобы не менять)" : "sk-…"}
        />
      </div>
      <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem", flexWrap: "wrap" }}>
        <button className="btn btn-primary" onClick={save} disabled={saving}>
          {saving ? "Сохраняем…" : "Сохранить"}
        </button>
        <button className="btn" onClick={doTest} disabled={testing}>
          {testing ? "Тестируем…" : "Тест соединения"}
        </button>
        <button className="btn" onClick={remove} disabled={saving}>
          Удалить
        </button>
      </div>
      {msg && <div className={msg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>{msg.text}</div>}
      {test && (
        <div className="job-log" style={{ marginTop: "0.75rem", maxHeight: "8rem" }}>
          <div className={test.ok ? "ok" : "err"}>тест: {test.ok ? "OK" : "ОШИБКА"} · {test.model}</div>
          {test.error && <div className="err">{test.error}</div>}
          {test.reply && <div>{test.reply}</div>}
        </div>
      )}
    </div>
  );
}
