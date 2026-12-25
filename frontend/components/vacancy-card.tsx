"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Vacancy } from "@/lib/types";
import { RelevanceBadge, SourceBadge, StatusBadge } from "./ui";

function splitReq(s: string | null): string[] {
  if (!s) return [];
  return s
    .split(";")
    .map((x) => x.trim())
    .filter(Boolean);
}

function ReqBlock({ title, value }: { title: string; value: string | null }) {
  const items = splitReq(value);
  if (items.length === 0) return null;
  return (
    <div>
      <h4 style={{ margin: "0.5rem 0 0.25rem", fontSize: "0.85rem" }}>{title}</h4>
      <ul className="req-list">
        {items.map((it, i) => (
          <li key={i}>{it}</li>
        ))}
      </ul>
    </div>
  );
}

export function VacancyCard({
  vacancy,
  onChanged,
}: {
  vacancy: Vacancy;
  onChanged: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [showApply, setShowApply] = useState(false);
  const [applying, setApplying] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [letter, setLetter] = useState("");
  const [hypothesis, setHypothesis] = useState("");
  const [customization, setCustomization] = useState("");

  const applied = vacancy.status === "отклик" || vacancy.status === "оффер";
  // hh — программный отклик; habr/getmatch — ручной (manual=true, только фиксация).
  const srcName = vacancy.source ?? "hh";
  const isManual = srcName !== "hh";

  async function doApply() {
    if (!vacancy.id || !vacancy.resume_slot) return;
    setApplying(true);
    setMsg(null);
    try {
      await api.applyToVacancy(
        vacancy.id,
        {
          resume: vacancy.resume_slot,
          letter: letter || undefined,
          hypothesis: hypothesis || undefined,
          customization: customization || undefined,
          manual: isManual ? true : undefined,
        },
        vacancy.source ?? undefined,
      );
      setMsg({ ok: true, text: isManual ? "Отклик зафиксирован" : "Отклик отправлен" });
      setShowApply(false);
      setLetter("");
      setHypothesis("");
      setCustomization("");
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось отправить отклик" });
    } finally {
      setApplying(false);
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
          <h3 style={{ margin: 0, fontSize: "1.05rem" }}>
            {vacancy.url ? (
              <a href={vacancy.url} target="_blank" rel="noreferrer">
                {vacancy.title || "Вакансия"}
              </a>
            ) : (
              vacancy.title || "Вакансия"
            )}
          </h3>
          <div className="muted">{vacancy.company || "Компания не указана"}</div>
        </div>
        <div className="chip-row">
          <SourceBadge source={vacancy.source} />
          <StatusBadge status={vacancy.status} />
          <RelevanceBadge relevance={vacancy.relevance} />
          {vacancy.fit_score != null && (
            <span className="badge badge-accent">fit {vacancy.fit_score}</span>
          )}
          {vacancy.top10 === "да" && <span className="badge badge-warning">топ-10</span>}
        </div>
      </div>

      <div className="muted" style={{ marginTop: "0.5rem" }}>
        {vacancy.salary || "вилка не указана"} · {vacancy.work_format || "формат не указан"} ·
        найдено {fmtDate(vacancy.found_at)}
        {vacancy.researched_at ? ` · исследовано ${fmtDate(vacancy.researched_at)}` : ""}
      </div>

      <div style={{ marginTop: "0.75rem", display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        <button className="btn btn-sm" onClick={() => setExpanded(!expanded)}>
          {expanded ? "Свернуть" : "Требования"}
        </button>
        {!applied && (
          <button className="btn btn-sm btn-primary" onClick={() => setShowApply(!showApply)}>
            {showApply ? "Закрыть" : "Откликнуться"}
          </button>
        )}
      </div>

      {expanded && (
        <div style={{ marginTop: "1rem" }}>
          <ReqBlock title="Базовые требования" value={vacancy.req_common} />
          <ReqBlock title="Ключевые требования" value={vacancy.req_key} />
          <ReqBlock title="Нишевые требования" value={vacancy.req_niche} />
          {vacancy.important && (
            <div>
              <h4 style={{ margin: "0.5rem 0 0.25rem", fontSize: "0.85rem" }}>Важное</h4>
              <p className="muted" style={{ margin: 0 }}>{vacancy.important}</p>
            </div>
          )}
          {vacancy.notes && (
            <div>
              <h4 style={{ margin: "0.5rem 0 0.25rem", fontSize: "0.85rem" }}>Примечания</h4>
              <p className="muted" style={{ margin: 0 }}>{vacancy.notes}</p>
            </div>
          )}
        </div>
      )}

      {showApply && (
        <div style={{ marginTop: "1rem", borderTop: "1px solid var(--border)", paddingTop: "1rem" }}>
          {isManual && (
            <p className="muted" style={{ margin: "0 0 0.75rem" }}>
              Отклик на {srcName} делается вручную на сайте — здесь фиксируется результат
              (guard + запись в журнал).
            </p>
          )}
          <div className="field">
            <label htmlFor={`letter-${vacancy.id}`}>Сопроводительное письмо</label>
            <textarea
              id={`letter-${vacancy.id}`}
              value={letter}
              onChange={(e) => setLetter(e.target.value)}
              placeholder="Почему вы подходите на эту вакансию…"
            />
          </div>
          <div className="form-row">
            <div className="field">
              <label htmlFor={`hyp-${vacancy.id}`}>Гипотеза</label>
              <input
                id={`hyp-${vacancy.id}`}
                value={hypothesis}
                onChange={(e) => setHypothesis(e.target.value)}
                placeholder="Чего ожидаем от отклика"
              />
            </div>
            <div className="field">
              <label htmlFor={`cust-${vacancy.id}`}>Кастомизация</label>
              <input
                id={`cust-${vacancy.id}`}
                value={customization}
                onChange={(e) => setCustomization(e.target.value)}
                placeholder="Что адаптировали"
              />
            </div>
          </div>
          <button className="btn btn-primary" onClick={doApply} disabled={applying}>
            {applying
              ? "Отправляем…"
              : isManual
                ? "Зафиксировать отклик"
                : "Отправить отклик"}
          </button>
          <span className="muted" style={{ marginLeft: "0.75rem" }}>
            Резюме: {vacancy.resume_slot || "—"}
          </span>
        </div>
      )}

      {msg && <div className={msg.ok ? "form-ok" : "form-error"} style={{ marginTop: "0.75rem" }}>{msg.text}</div>}
    </div>
  );
}
