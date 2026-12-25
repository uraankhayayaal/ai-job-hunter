"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import type { BoostResult, ResumeHistoryEntry, ResumeSlot } from "@/lib/types";
import { Empty } from "./ui";

export function ResumeSlotCard({
  slot,
  onChanged,
}: {
  slot: ResumeSlot;
  onChanged: () => void;
}) {
  const [role, setRole] = useState(slot.role ?? "");
  const [title, setTitle] = useState(slot.title ?? "");
  const [keywords, setKeywords] = useState(slot.keywords ?? "");
  const [visibility, setVisibility] = useState(slot.visibility ?? "");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [boosting, setBoosting] = useState(false);
  const [boost, setBoost] = useState<BoostResult | null>(null);
  const [boostErr, setBoostErr] = useState<string | null>(null);

  const [history, setHistory] = useState<ResumeHistoryEntry[]>([]);
  const [histLoading, setHistLoading] = useState(true);
  const [hCycle, setHCycle] = useState("");
  const [hChanged, setHChanged] = useState("");
  const [hHypothesis, setHHypothesis] = useState("");
  const [hImpact, setHImpact] = useState("");
  const [adding, setAdding] = useState(false);
  const [addMsg, setAddMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const loadHistory = useCallback(async () => {
    setHistLoading(true);
    try {
      const res = await api.resumeHistory(slot.slot);
      setHistory(res.items);
    } catch {
      setHistory([]);
    } finally {
      setHistLoading(false);
    }
  }, [slot.slot]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  async function save() {
    setSaving(true);
    setSaveMsg(null);
    try {
      await api.updateResume(slot.slot, {
        role: role || undefined,
        title: title || undefined,
        keywords: keywords || undefined,
        visibility: visibility || undefined,
      });
      setSaveMsg({ ok: true, text: "Сохранено" });
      onChanged();
    } catch (e) {
      setSaveMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSaving(false);
    }
  }

  async function doBoost() {
    setBoosting(true);
    setBoost(null);
    setBoostErr(null);
    try {
      const res = await api.boostResume(slot.slot);
      setBoost(res);
    } catch (e) {
      setBoostErr(e instanceof ApiError ? e.message : "Не удалось поднять резюме");
    } finally {
      setBoosting(false);
    }
  }

  async function addHistory() {
    if (!hCycle.trim() || !hChanged.trim()) return;
    setAdding(true);
    setAddMsg(null);
    try {
      await api.addResumeHistory(slot.slot, {
        cycle: hCycle,
        changed: hChanged,
        hypothesis: hHypothesis || undefined,
        impact: hImpact || undefined,
      });
      setHCycle("");
      setHChanged("");
      setHHypothesis("");
      setHImpact("");
      setAddMsg({ ok: true, text: "Запись добавлена" });
      loadHistory();
    } catch (e) {
      setAddMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось добавить запись" });
    } finally {
      setAdding(false);
    }
  }

  return (
    <div className="card">
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          gap: "1rem",
          flexWrap: "wrap",
          alignItems: "center",
        }}
      >
        <h2 style={{ margin: 0 }}>
          {slot.slot}
          {slot.role ? ` · ${slot.role}` : slot.title ? ` · ${slot.title}` : ""}
        </h2>
        <button className="btn" onClick={doBoost} disabled={boosting}>
          {boosting ? "Поднимаем…" : "Поднять резюме"}
        </button>
      </div>

      {boost && (
        <div className="form-ok" style={{ marginTop: "0.75rem" }}>
          Поднято {fmtDateTime(boost.boosted_at)}
          {boost.evidence ? ` · ${boost.evidence}` : ""}
        </div>
      )}
      {boostErr && <div className="form-error" style={{ marginTop: "0.75rem" }}>{boostErr}</div>}

      <div style={{ marginTop: "1rem" }}>
        <div className="form-row">
          <div className="field">
            <label htmlFor={`role-${slot.slot}`}>Роль</label>
            <input id={`role-${slot.slot}`} value={role} onChange={(e) => setRole(e.target.value)} placeholder="Go-разработчик" />
          </div>
          <div className="field">
            <label htmlFor={`title-${slot.slot}`}>Название</label>
            <input id={`title-${slot.slot}`} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Название резюме" />
          </div>
        </div>
        <div className="field">
          <label htmlFor={`kw-${slot.slot}`}>Ключевые слова</label>
          <textarea
            id={`kw-${slot.slot}`}
            value={keywords}
            onChange={(e) => setKeywords(e.target.value)}
            placeholder="go, kubernetes, ai-агенты…"
          />
        </div>
        <div className="form-row">
          <div className="field">
            <label htmlFor={`vis-${slot.slot}`}>Видимость</label>
            <input id={`vis-${slot.slot}`} value={visibility} onChange={(e) => setVisibility(e.target.value)} placeholder="public / hidden" />
          </div>
          <div className="field" style={{ alignSelf: "flex-end" }}>
            <button className="btn btn-primary" onClick={save} disabled={saving}>
              {saving ? "Сохраняем…" : "Сохранить"}
            </button>
          </div>
        </div>
        {saveMsg && <div className={saveMsg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.5rem" }}>{saveMsg.text}</div>}
      </div>

      <div style={{ marginTop: "1.25rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
        <h3 style={{ margin: "0 0 0.75rem", fontSize: "1rem" }}>История правок</h3>
        {histLoading ? (
          <span className="muted">Загрузка…</span>
        ) : history.length === 0 ? (
          <Empty text="История пуста" />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            {history.map((h, i) => (
              <div key={i} className="card" style={{ background: "var(--surface)" }}>
                <div className="chip-row">
                  <span className="badge badge-accent">{h.cycle}</span>
                  {h.created_at && <span className="muted">{fmtDateTime(h.created_at)}</span>}
                </div>
                {h.changed && <p style={{ margin: "0.5rem 0 0" }}>{h.changed}</p>}
                {h.hypothesis && <p className="muted" style={{ margin: "0.25rem 0 0" }}>Зачем: {h.hypothesis}</p>}
                {h.impact && <p className="muted" style={{ margin: "0.25rem 0 0" }}>Влияние: {h.impact}</p>}
              </div>
            ))}
          </div>
        )}

        <div style={{ marginTop: "1rem" }}>
          <div className="form-row">
            <div className="field">
              <label htmlFor={`hc-${slot.slot}`}>Цикл</label>
              <input id={`hc-${slot.slot}`} value={hCycle} onChange={(e) => setHCycle(e.target.value)} placeholder="2026-W52" />
            </div>
            <div className="field">
              <label htmlFor={`hh-${slot.slot}`}>Что изменили</label>
              <input id={`hh-${slot.slot}`} value={hChanged} onChange={(e) => setHChanged(e.target.value)} placeholder="добавил Go, k8s" />
            </div>
          </div>
          <div className="form-row">
            <div className="field">
              <label htmlFor={`hhyp-${slot.slot}`}>Гипотеза</label>
              <input id={`hhyp-${slot.slot}`} value={hHypothesis} onChange={(e) => setHHypothesis(e.target.value)} placeholder="ожидание влияния" />
            </div>
            <div className="field">
              <label htmlFor={`him-${slot.slot}`}>Влияние</label>
              <input id={`him-${slot.slot}`} value={hImpact} onChange={(e) => setHImpact(e.target.value)} placeholder="метрики до → после" />
            </div>
          </div>
          <button className="btn" onClick={addHistory} disabled={adding || !hCycle.trim() || !hChanged.trim()}>
            {adding ? "Добавляем…" : "Добавить запись"}
          </button>
          {addMsg && <div className={addMsg.ok ? "form-ok" : "form-error"} style={{ marginLeft: "0.75rem" }}>{addMsg.text}</div>}
        </div>
      </div>
    </div>
  );
}
