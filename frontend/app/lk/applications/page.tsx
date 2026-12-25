"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Application } from "@/lib/types";
import { Empty, Loading } from "@/components/ui";
import { ApplicationCard } from "@/components/application-card";

const APP_STATUSES = [
  "отправлен",
  "просмотрен",
  "приглашение",
  "собеседование",
  "оффер",
  "отказ",
];
const PAGE_SIZE = 30;

interface Filters {
  resume: string;
  status: string;
}

const EMPTY_FILTERS: Filters = { resume: "", status: "" };

export default function ApplicationsPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [items, setItems] = useState<Application[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listApplications({
        resume: filters.resume || undefined,
        status: filters.status || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось загрузить отклики");
    } finally {
      setLoading(false);
    }
  }, [filters, offset]);

  useEffect(() => {
    load();
  }, [load]);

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
        <h1>Отклики</h1>
        <span className="muted">{total} всего</span>
      </div>

      <div className="card">
        <div className="filters">
          <div className="field">
            <label htmlFor="a-resume">Резюме</label>
            <select id="a-resume" value={filters.resume} onChange={(e) => set("resume", e.target.value)}>
              <option value="">Все</option>
              <option value="R1">R1</option>
              <option value="R2">R2</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="a-status">Статус</label>
            <select id="a-status" value={filters.status} onChange={(e) => set("status", e.target.value)}>
              <option value="">Все</option>
              {APP_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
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
          <Empty text="Откликов пока нет" />
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {items.map((a) => (
            <ApplicationCard key={`${a.resume_slot}-${a.vacancy_id}`} app={a} onChanged={load} />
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
          <button className="btn btn-sm" disabled={page >= pages} onClick={() => setOffset(offset + PAGE_SIZE)}>
            Вперёд →
          </button>
        </div>
      )}
    </>
  );
}
