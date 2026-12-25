"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { ExcludedCompany, ProfileView } from "@/lib/types";

export function SettingsProfile() {
  const [profile, setProfile] = useState<ProfileView | null>(null);
  const [companies, setCompanies] = useState<ExcludedCompany[]>([]);
  const [newName, setNewName] = useState("");
  const [newReason, setNewReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const p = await api.getProfile();
      setProfile(p);
      setCompanies(p.excluded_companies ?? []);
    } catch {
      setProfile(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function persist(list: ExcludedCompany[]) {
    setSaving(true);
    setMsg(null);
    try {
      const p = await api.putProfile({ excluded_companies: list });
      setProfile(p);
      setCompanies(p.excluded_companies ?? []);
      setMsg({ ok: true, text: "Сохранено" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось сохранить" });
    } finally {
      setSaving(false);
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
    persist(next);
  }

  function removeCompany(name: string) {
    persist(companies.filter((c) => c.name !== name));
  }

  return (
    <div className="card">
      <h2>Профиль</h2>

      <h3 style={{ margin: "0 0 0.5rem", fontSize: "1rem" }}>Исключённые компании</h3>
      <p className="muted" style={{ margin: "0 0 0.75rem" }}>
        Резюме скрыто от этих компаний; отклики на них блокируются.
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
                {c.added_at && <span className="muted"> · {fmtDate(c.added_at)}</span>}
              </div>
              <button className="btn btn-sm" onClick={() => removeCompany(c.name)} disabled={saving}>
                Убрать
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="form-row">
        <div className="field" style={{ flex: 1 }}>
          <label htmlFor="exc-name">Компания</label>
          <input id="exc-name" value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Название" />
        </div>
        <div className="field" style={{ flex: 1 }}>
          <label htmlFor="exc-reason">Причина</label>
          <input id="exc-reason" value={newReason} onChange={(e) => setNewReason(e.target.value)} placeholder="необязательно" />
        </div>
        <div className="field" style={{ alignSelf: "flex-end" }}>
          <button className="btn" onClick={addCompany} disabled={saving || !newName.trim()}>
            Добавить
          </button>
        </div>
      </div>
      {msg && <div className={msg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>{msg.text}</div>}

      {profile && Object.keys(profile.resume_hashes).length > 0 && (
        <div style={{ marginTop: "1.5rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
          <h3 style={{ margin: "0 0 0.5rem", fontSize: "1rem" }}>Hash-и резюме</h3>
          <div className="chip-row">
            {Object.entries(profile.resume_hashes).map(([slot, hash]) => (
              <span key={slot} className="badge">
                {slot}: {hash.slice(0, 8)}…
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
