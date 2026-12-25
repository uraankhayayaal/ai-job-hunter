"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Application } from "@/lib/types";
import { StatusBadge } from "./ui";

const APP_STATUSES = [
  "отправлен",
  "просмотрен",
  "приглашение",
  "собеседование",
  "оффер",
  "отказ",
];

export function ApplicationCard({
  app,
  onChanged,
}: {
  app: Application;
  onChanged: () => void;
}) {
  const [status, setStatus] = useState(app.status ?? "");
  const [notes, setNotes] = useState(app.notes ?? "");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const dirty = status !== (app.status ?? "") || notes !== (app.notes ?? "");

  async function save() {
    if (!app.vacancy_id || !app.resume_slot) return;
    setSaving(true);
    setMsg(null);
    try {
      await api.updateApplication(app.vacancy_id, app.resume_slot, {
        status: status || undefined,
        notes: notes || undefined,
      });
      setMsg({ ok: true, text: "Сохранено" });
      onChanged();
    } catch (e) {
      setMsg({
        ok: false,
        text: e instanceof ApiError ? e.message : "Не удалось сохранить",
      });
    } finally {
      setSaving(false);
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
          alignItems: "flex-start",
        }}
      >
        <div style={{ minWidth: "0" }}>
          <h3 style={{ margin: 0, fontSize: "1.05rem" }}>{app.title || "Вакансия"}</h3>
          <div className="muted">{app.company || "Компания не указана"}</div>
        </div>
        <div className="chip-row">
          <StatusBadge status={app.status} />
          {app.resume_slot && <span className="badge badge-accent">{app.resume_slot}</span>}
        </div>
      </div>

      <div className="muted" style={{ marginTop: "0.5rem" }}>
        Отклик: {fmtDate(app.applied_at)}
      </div>

      {app.hypothesis && (
        <div style={{ marginTop: "0.75rem" }}>
          <h4 style={{ margin: "0 0 0.25rem", fontSize: "0.85rem" }}>Гипотеза</h4>
          <p className="muted" style={{ margin: 0 }}>{app.hypothesis}</p>
        </div>
      )}
      {app.customization && (
        <div style={{ marginTop: "0.75rem" }}>
          <h4 style={{ margin: "0 0 0.25rem", fontSize: "0.85rem" }}>Кастомизация</h4>
          <p className="muted" style={{ margin: 0 }}>{app.customization}</p>
        </div>
      )}

      <div style={{ marginTop: "1rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
        <div className="form-row">
          <div className="field">
            <label htmlFor={`st-${app.vacancy_id}`}>Статус</label>
            <select
              id={`st-${app.vacancy_id}`}
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">—</option>
              {APP_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="field">
          <label htmlFor={`notes-${app.vacancy_id}`}>Примечания / исход</label>
          <textarea
            id={`notes-${app.vacancy_id}`}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Итог, выводы…"
          />
        </div>
        <button className="btn btn-primary" onClick={save} disabled={saving || !dirty}>
          {saving ? "Сохраняем…" : "Сохранить"}
        </button>
        {msg && (
          <div className={msg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>
            {msg.text}
          </div>
        )}
      </div>
    </div>
  );
}
