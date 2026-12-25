"use client";

import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { StatMetrics, StatsSummary } from "@/lib/types";
import { Empty, Loading } from "@/components/ui";

const METRIC_ROWS: { key: keyof StatMetrics; label: string }[] = [
  { key: "applications", label: "Отклики" },
  { key: "invitations", label: "Приглашения" },
  { key: "rejections", label: "Отказы" },
  { key: "investigated", label: "Исследовано" },
  { key: "no_response", label: "Безответа" },
];

export function StatsPanel() {
  const [stats, setStats] = useState<StatsSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .stats()
      .then(setStats)
      .catch((e) =>
        setError(e instanceof ApiError ? e.message : "Не удалось загрузить статистику"),
      )
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <Loading text="Загружаем статистику…" />;
  if (error) return <div className="form-error">{error}</div>;
  if (!stats || stats.weeks.length === 0) return <Empty text="Нет данных" />;

  const maxByMetric: Record<string, number> = {};
  for (const row of METRIC_ROWS) {
    maxByMetric[row.key] = Math.max(1, ...stats.weeks.map((w) => w[row.key]));
  }

  return (
    <div className="card">
      <h2>Статистика</h2>
      <p className="muted">
        Окно: {stats.window_weeks} нед. · срез {stats.ref}
      </p>

      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Метрика</th>
              {stats.weeks.map((w) => (
                <th key={w.index}>{w.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {METRIC_ROWS.map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                {stats.weeks.map((w) => {
                  const val = w[row.key];
                  const pct = Math.round((val / maxByMetric[row.key]) * 100);
                  return (
                    <td key={w.index}>
                      <div className="stat-cell">
                        <span className="stat-cell-num">{val}</span>
                        <div className="bar-track">
                          <div className="bar-fill" style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>По дням (эта неделя)</h3>
      <div className="day-row">
        {stats.days.map((d) => (
          <div
            key={d.date}
            className="day-cell"
            title={`${d.date}: отклики ${d.applications}, приглашения ${d.invitations}, отказы ${d.rejections}, исследовано ${d.investigated}, безответа ${d.no_response}`}
          >
            <div className="day-cell-wd">{d.weekday}</div>
            <div className="day-cell-num">{d.applications}</div>
            <div className="day-cell-sub">{d.investigated} искл.</div>
          </div>
        ))}
      </div>
    </div>
  );
}
