"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import type {
  HHConnectionView,
  HHTestResult,
  SidecarStartResult,
  SidecarStatus,
  SidecarSyncResult,
} from "@/lib/types";

const SLOTS = ["R1", "R2"];

interface SlotForm {
  hash: string;
  title: string;
  role: string;
}

export function SettingsHH() {
  const [conn, setConn] = useState<HHConnectionView | null>(null);
  const [test, setTest] = useState<HHTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [form, setForm] = useState<Record<string, SlotForm>>({
    R1: { hash: "", title: "", role: "" },
    R2: { hash: "", title: "", role: "" },
  });
  const [connecting, setConnecting] = useState(false);
  const [connMsg, setConnMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [sidecar, setSidecar] = useState<SidecarStatus | null>(null);
  const [sidecarStart, setSidecarStart] = useState<SidecarStartResult | null>(null);
  const [sidecarSync, setSidecarSync] = useState<SidecarSyncResult | null>(null);
  const [sidecarBusy, setSidecarBusy] = useState(false);
  const [sidecarErr, setSidecarErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const c = await api.getHHConnection();
      setConn(c);
    } catch {
      setConn(null);
    }
    try {
      const s = await api.getSidecar();
      setSidecar(s);
    } catch {
      setSidecar(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function setSlot(slot: string, key: keyof SlotForm, value: string) {
    setForm((f) => ({ ...f, [slot]: { ...f[slot], [key]: value } }));
  }

  async function doConnect() {
    setConnecting(true);
    setConnMsg(null);
    try {
      const resumes: Record<string, { hash: string; title?: string; role?: string }> = {};
      for (const s of SLOTS) {
        if (form[s].hash.trim()) {
          resumes[s] = {
            hash: form[s].hash.trim(),
            title: form[s].title.trim() || undefined,
            role: form[s].role.trim() || undefined,
          };
        }
      }
      if (Object.keys(resumes).length === 0) {
        setConnMsg({ ok: false, text: "Укажите хотя бы один hash резюме" });
        return;
      }
      const res = await api.connectHH({ resumes });
      setConn(res);
      setConnMsg({ ok: true, text: "hh.ru подключён" });
      setForm({ R1: { hash: "", title: "", role: "" }, R2: { hash: "", title: "", role: "" } });
    } catch (e) {
      setConnMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось подключиться" });
    } finally {
      setConnecting(false);
    }
  }

  async function doTest() {
    setTesting(true);
    setTest(null);
    try {
      const res = await api.testHHConnection();
      setTest(res);
    } catch (e) {
      setTest({
        ok: false,
        mode: "",
        cdp: { reachable: false, version: null, error: e instanceof ApiError ? e.message : "ошибка" },
        slots: [],
        errors: [e instanceof ApiError ? e.message : "ошибка"],
      });
    } finally {
      setTesting(false);
    }
  }

  async function doSidecar(action: "start" | "stop" | "sync") {
    setSidecarBusy(true);
    setSidecarErr(null);
    try {
      if (action === "start") {
        const res = await api.startSidecar();
        setSidecarStart(res);
        setSidecarSync(null);
      } else if (action === "stop") {
        await api.stopSidecar();
        setSidecarStart(null);
        setSidecarSync(null);
      } else {
        const res = await api.syncSidecar();
        setSidecarSync(res);
      }
      await load();
    } catch (e) {
      setSidecarErr(e instanceof ApiError ? e.message : "Операция не выполнена");
    } finally {
      setSidecarBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>hh.ru</h2>

      {conn && (
        <div style={{ marginBottom: "1rem" }}>
          <div className="chip-row">
            <span className={`badge ${conn.connected ? "badge-success" : "badge-danger"}`}>
              {conn.connected ? "подключено" : "не подключено"}
            </span>
            <span className="badge">режим: {conn.mode}</span>
            <span className={`badge ${conn.cdp.reachable ? "badge-success" : "badge-danger"}`}>
              CDP: {conn.cdp.reachable ? `доступен${conn.cdp.version ? ` (${conn.cdp.version})` : ""}` : "недоступен"}
            </span>
          </div>
          {Object.keys(conn.slots).length > 0 && (
            <div className="chip-row" style={{ marginTop: "0.5rem" }}>
              {Object.entries(conn.slots).map(([slot, info]) => (
                <span key={slot} className="badge">
                  {slot}: {info.has_hash ? info.title || "hash есть" : "нет hash"}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="form-row">
        {SLOTS.map((s) => (
          <div key={s} className="field" style={{ flex: 1 }}>
            <label htmlFor={`hh-${s}-hash`}>{s} — hash резюме</label>
            <input
              id={`hh-${s}-hash`}
              value={form[s].hash}
              onChange={(e) => setSlot(s, "hash", e.target.value)}
              placeholder="hash из hh.ru"
            />
            <div className="form-row" style={{ marginTop: "0.5rem" }}>
              <input
                value={form[s].title}
                onChange={(e) => setSlot(s, "title", e.target.value)}
                placeholder="название"
                aria-label={`${s} название`}
              />
              <input
                value={form[s].role}
                onChange={(e) => setSlot(s, "role", e.target.value)}
                placeholder="роль"
                aria-label={`${s} роль`}
              />
            </div>
          </div>
        ))}
      </div>
      <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem", flexWrap: "wrap" }}>
        <button className="btn btn-primary" onClick={doConnect} disabled={connecting}>
          {connecting ? "Подключаем…" : "Подключить"}
        </button>
        <button className="btn" onClick={doTest} disabled={testing}>
          {testing ? "Тестируем…" : "Тест соединения"}
        </button>
      </div>
      {connMsg && <div className={connMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>{connMsg.text}</div>}
      {test && (
        <div className="job-log" style={{ marginTop: "0.75rem", maxHeight: "10rem" }}>
          <div className={test.ok ? "ok" : "err"}>тест: {test.ok ? "OK" : "ОШИБКА"} · режим {test.mode}</div>
          <div>CDP: {test.cdp.reachable ? "доступен" : `недоступен${test.cdp.error ? ` — ${test.cdp.error}` : ""}`}</div>
          {test.slots.length > 0 && <div>слоты: {test.slots.join(", ")}</div>}
          {test.errors.map((e, i) => (
            <div key={i} className="err">{e}</div>
          ))}
        </div>
      )}

      <div style={{ marginTop: "1.5rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
        <h3 style={{ margin: "0 0 0.5rem", fontSize: "1rem" }}>noVNC (логин / капча)</h3>
        <p className="muted" style={{ margin: "0 0 0.75rem" }}>
          Per-user браузер: логин в hh.ru или решение капчи через noVNC. Доступно в pool-режиме.
        </p>
        {sidecar && (
          <div className="chip-row" style={{ marginBottom: "0.75rem" }}>
            <span className={`badge ${sidecar.running ? "badge-success" : "badge-danger"}`}>
              {sidecar.running ? "запущен" : "остановлен"}
            </span>
            {sidecar.running && sidecar.started_at && (
              <span className="muted">с {fmtDateTime(sidecar.started_at)}</span>
            )}
          </div>
        )}
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <button className="btn btn-primary" onClick={() => doSidecar("start")} disabled={sidecarBusy}>
            Запустить noVNC
          </button>
          <button className="btn" onClick={() => doSidecar("sync")} disabled={sidecarBusy || !sidecar?.running}>
            Синхронизировать сессию
          </button>
          <button className="btn" onClick={() => doSidecar("stop")} disabled={sidecarBusy || !sidecar?.running}>
            Остановить
          </button>
        </div>
        {sidecarErr && <div className="form-error" style={{ marginTop: "0.75rem" }}>{sidecarErr}</div>}
        {sidecarSync && (
          <div className="form-ok" style={{ marginTop: "0.75rem" }}>
            Сессия сохранена{sidecarSync.hh_session ? " · hh.ru-сессия обнаружена" : " · hh.ru-сессия не найдена"}
          </div>
        )}
        {sidecarStart && (
          <div style={{ marginTop: "1rem" }}>
            <div className="form-row">
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="novnc-url">noVNC URL</label>
                <input id="novnc-url" readOnly value={sidecarStart.novnc_url} />
              </div>
              <div className="field">
                <label htmlFor="vnc-pass">VNC-пароль</label>
                <input id="vnc-pass" readOnly value={sidecarStart.vnc_password} />
              </div>
            </div>
            {sidecarStart.state_injected && (
              <div className="muted" style={{ marginTop: "0.5rem" }}>
                Текущая сессия пула влита в sidecar.
              </div>
            )}
            <iframe
              src={sidecarStart.novnc_url}
              title="noVNC"
              style={{ width: "100%", height: "70vh", border: "1px solid var(--border)", borderRadius: "8px", marginTop: "0.75rem" }}
            />
          </div>
        )}
      </div>
    </div>
  );
}
