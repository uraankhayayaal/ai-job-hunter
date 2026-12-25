"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, ApiError } from "@/lib/api";
import type { MonitoringEvent, MonitoringMetrics, MonitoringStatus } from "@/lib/types";
import { fmtDateTime } from "@/lib/format";
import { Empty, Loading } from "@/components/ui";

const REFRESH_MS = 30_000;

function eventTypes(m: MonitoringMetrics): string[] {
  const types = new Set<string>();
  Object.keys(m.totals).forEach((t) => types.add(t));
  Object.values(m.by_source).forEach((byType) =>
    Object.keys(byType).forEach((t) => types.add(t)),
  );
  return Array.from(types).sort();
}

export default function StatusPage() {
  const [status, setStatus] = useState<MonitoringStatus | null>(null);
  const [metrics, setMetrics] = useState<MonitoringMetrics | null>(null);
  const [events, setEvents] = useState<MonitoringEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const [s, m, e] = await Promise.all([
        api.getStatus(),
        api.getMetrics(60).catch(() => null),
        api.getEvents(20).catch(() => ({ items: [] as MonitoringEvent[], total: 0 })),
      ]);
      setStatus(s);
      setMetrics(m);
      setEvents(e.items);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось загрузить статус");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(id);
  }, [refresh]);

  if (loading) {
    return (
      <div className="legal-wrap">
        <div className="status-inner">
          <Loading />
        </div>
      </div>
    );
  }

  const s = status;
  return (
    <div className="legal-wrap">
      <div className="status-inner">
        <Link href="/" className="legal-back">
          ← На главную
        </Link>
        <div className="page-head">
          <h1>Статус системы</h1>
          {s && (
            <span
              className={`badge ${s.status === "ok" ? "badge-success" : "badge-danger"}`}
            >
              {s.status === "ok" ? "Operational" : "Degraded"}
            </span>
          )}
        </div>
        {error && <div className="form-error">{error}</div>}
        {s && (
          <p className="updated">
            Проверено: {fmtDateTime(s.checked_at)} · аптайм: {Math.floor(s.uptime_s / 60)} мин ·
            алерты: {s.alerts_enabled ? "вкл" : "выкл"}
          </p>
        )}

        {s && (
          <div className="stat-grid">
            <div className="stat">
              <div className="num">{s.database ? "OK" : "ERR"}</div>
              <div className="label">База данных</div>
            </div>
            <div className="stat">
              <div className="num">{s.browser.reachable ? "OK" : "ERR"}</div>
              <div className="label">Браузер CDP</div>
            </div>
            {s.browser.pool && (
              <div className="stat">
                <div className="num">{s.browser.pool.active}</div>
                <div className="label">Активных в пуле</div>
              </div>
            )}
            {s.browser.pool && (
              <div className="stat">
                <div className="num">{s.browser.pool.errors_total}</div>
                <div className="label">Ошибок пула (всего)</div>
              </div>
            )}
          </div>
        )}

        {s && (
          <div className="card">
            <h2>Браузер</h2>
            <p className="muted mono">{s.browser.cdp_url}</p>
            {s.browser.pool_enabled && s.browser.pool ? (
              <div className="chip-row">
                <span className="badge">активных: {s.browser.pool.active}</span>
                <span className="badge">пользователей: {s.browser.pool.users.length}</span>
                <span className="badge">эвиктов: {s.browser.pool.evicted_total}</span>
                <span className="badge">ошибок: {s.browser.pool.errors_total}</span>
              </div>
            ) : (
              <p className="muted">Пул пользователей не включён (shared_browser).</p>
            )}
          </div>
        )}

        {metrics && (
          <div className="card">
            <h2>Метрики (последние {metrics.window_minutes} мин)</h2>
            {Object.keys(metrics.totals).length > 0 ? (
              <div className="chip-row">
                {Object.entries(metrics.totals).map(([type, count]) => (
                  <span key={type} className="badge">
                    {type}: {count}
                  </span>
                ))}
              </div>
            ) : (
              <Empty text="Событий за окно нет" />
            )}
            {Object.keys(metrics.by_source).length > 0 && (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th>Источник</th>
                      {eventTypes(metrics).map((t) => (
                        <th key={t}>{t}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(metrics.by_source).map(([source, byType]) => (
                      <tr key={source}>
                        <td>{source}</td>
                        {eventTypes(metrics).map((t) => (
                          <td key={t}>{byType[t] ?? 0}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        <div className="card">
          <h2>Последние события</h2>
          {events.length > 0 ? (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Время</th>
                    <th>Тип</th>
                    <th>Источник</th>
                    <th>Детали</th>
                  </tr>
                </thead>
                <tbody>
                  {events.map((ev) => (
                    <tr key={ev.id}>
                      <td>{fmtDateTime(ev.created_at)}</td>
                      <td>
                        <span className="badge">{ev.event_type}</span>
                      </td>
                      <td>{ev.source ?? "—"}</td>
                      <td className="mono">{ev.detail ? JSON.stringify(ev.detail) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty text="Событий ещё нет" />
          )}
        </div>
      </div>
    </div>
  );
}
