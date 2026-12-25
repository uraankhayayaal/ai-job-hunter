"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Vacancy } from "@/lib/types";
import { Empty, Loading } from "@/components/ui";
import { VacancyCard } from "@/components/vacancy-card";

const VACANCY_STATUSES = [
  "не просмотрена",
  "проанализирована",
  "рассматриваю",
  "отклик",
  "ответ",
  "собеседование",
  "оффер",
  "отказ",
  "закрыта",
];
const RELEVANCES = ["высокая", "средняя", "низкая", "не оценена"];
const PAGE_SIZE = 30;

interface Filters {
  resume: string;
  status: string;
  relevance: string;
  top10: boolean;
  source: string;
  q: string;
}

const EMPTY_FILTERS: Filters = {
  resume: "",
  status: "",
  relevance: "",
  top10: false,
  source: "",
  q: "",
};

export default function VacanciesPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [items, setItems] = useState<Vacancy[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listVacancies({
        resume: filters.resume || undefined,
        status: filters.status || undefined,
        relevance: filters.relevance || undefined,
        top10: filters.top10 || undefined,
        source: filters.source || undefined,
        q: filters.q || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось загрузить вакансии");
    } finally {
      setLoading(false);
    }
  }, [filters, offset]);

  useEffect(() => {
    const t = setTimeout(load, filters.q ? 300 : 0);
    return () => clearTimeout(t);
  }, [load, filters.q]);

  function set<K extends keyof Filters>(key: K, value: Filters[K]) {
    setOffset(0);
    setFilters((f) => ({ ...f, [key]: value }));
  }

  function reset() {
    setOffset(0);
    setFilters(EMPTY_FILTERS);
  }

  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const page = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <>
      <div className="page-head">
        <h1>Вакансии</h1>
        <span className="muted">{total} в пуле</span>
      </div>

      <div className="card">
        <div className="filters">
          <div className="field">
            <label htmlFor="f-resume">Резюме</label>
            <select id="f-resume" value={filters.resume} onChange={(e) => set("resume", e.target.value)}>
              <option value="">Все</option>
              <option value="R1">R1</option>
              <option value="R2">R2</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-status">Статус</label>
            <select id="f-status" value={filters.status} onChange={(e) => set("status", e.target.value)}>
              <option value="">Все</option>
              {VACANCY_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-rel">Релевантность</label>
            <select id="f-rel" value={filters.relevance} onChange={(e) => set("relevance", e.target.value)}>
              <option value="">Все</option>
              {RELEVANCES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-source">Источник</label>
            <select id="f-source" value={filters.source} onChange={(e) => set("source", e.target.value)}>
              <option value="">Все</option>
              <option value="hh">hh</option>
              <option value="habr">habr</option>
              <option value="getmatch">getmatch</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-q">Поиск</label>
            <input
              id="f-q"
              value={filters.q}
              onChange={(e) => set("q", e.target.value)}
              placeholder="компания / название"
            />
          </div>
          <div className="field">
            <label htmlFor="f-top">Топ-10</label>
            <select id="f-top" value={filters.top10 ? "да" : ""} onChange={(e) => set("top10", e.target.value === "да")}>
              <option value="">Все</option>
              <option value="да">топ-10</option>
            </select>
          </div>
          <button className="btn" onClick={reset}>
            Сбросить
          </button>
        </div>
      </div>

      {error && <div className="form-error">{error}</div>}

      {loading ? (
        <Loading />
      ) : items.length === 0 ? (
        <div className="card">
          <Empty text="Вакансий не найдено" />
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {items.map((v) => (
            <VacancyCard key={`${v.resume_slot}-${v.id}`} vacancy={v} onChanged={load} />
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="pager">
          <button className="btn btn-sm" disabled={page <= 1} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
            ← Назад
          </button>
          <span className="muted">
            страница {page} из {pages}
          </span>
          <button
            className="btn btn-sm"
            disabled={page >= pages}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Вперёд →
          </button>
        </div>
      )}
    </>
  );
}
