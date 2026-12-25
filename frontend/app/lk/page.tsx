"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Cycle, Dashboard, Job } from "@/lib/types";
import { fmtDateTime } from "@/lib/format";
import { Empty, Loading, SourceBadge, StatusBadge } from "@/components/ui";
import { JobProgress } from "@/components/job-progress";
import { StatsPanel } from "@/components/stats-panel";

const ACTIVE = new Set(["queued", "running"]);

export default function DashboardPage() {
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [cycle, setCycle] = useState<Cycle | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [activeJob, setActiveJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const [d, c, j] = await Promise.all([
        api.dashboard(),
        api.currentCycle().catch(() => null),
        api.listJobs(20),
      ]);
      setDash(d);
      setCycle(c);
      setJobs(j.items);
      const active = j.items.find((x) => ACTIVE.has(x.status)) ?? null;
      setActiveJob((prev) => prev ?? active);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось загрузить данные");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  async function startCycle() {
    setStarting(true);
    setError(null);
    try {
      const job = await api.startJob({ type: "cycle" });
      setActiveJob(job);
      setJobs((prev) => [job, ...prev]);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось запустить цикл");
    } finally {
      setStarting(false);
    }
  }

  function onTerminal() {
    refresh();
  }

  if (loading) return <Loading />;

  const v = dash?.vacancies;
  const a = dash?.applications;
  const cycleRunning = jobs.some((j) => ACTIVE.has(j.status));
  const bySourceRows = v && a
    ? Array.from(
        new Set([
          ...Object.keys(v.by_source ?? {}),
          ...Object.keys(a.by_source ?? {}),
        ]),
      )
        .sort()
        .map((source) => ({
          source,
          vac: v.by_source?.[source],
          app: a.by_source?.[source],
        }))
    : [];

  return (
    <>
      <div className="page-head">
        <h1>Дашборд</h1>
        <button
          className="btn btn-primary"
          onClick={startCycle}
          disabled={starting || cycleRunning}
        >
          {starting ? "Запускаем…" : "Запустить цикл"}
        </button>
      </div>

      {error && <div className="form-error">{error}</div>}

      {dash && v && a && (
        <div className="stat-grid">
          <div className="stat">
            <div className="num">{v.total}</div>
            <div className="label">Вакансий в пуле</div>
          </div>
          <div className="stat">
            <div className="num">{v.researched}</div>
            <div className="label">Исследовано</div>
          </div>
          <div className="stat">
            <div className="num">{v.top10}</div>
            <div className="label">Топ-10</div>
          </div>
          <div className="stat">
            <div className="num">{a.total}</div>
            <div className="label">Откликов</div>
          </div>
          <div className="stat">
            <div className="num">{a.invitations}</div>
            <div className="label">Приглашений</div>
          </div>
          <div className="stat">
            <div className="num">{(a.conversion * 100).toFixed(1)}%</div>
            <div className="label">Конверсия</div>
          </div>
        </div>
      )}

      <StatsPanel />

      {activeJob && (
        <div className="card">
          <h2>
            Активный цикл <StatusBadge status={activeJob.status} />
          </h2>
          <p className="muted">
            Джоб #{activeJob.id}
            {activeJob.current_step ? ` · шаг: ${activeJob.current_step}` : ""} ·{" "}
            {fmtDateTime(activeJob.started_at)}
          </p>
          <JobProgress job={activeJob} onTerminal={onTerminal} />
        </div>
      )}

      <div className="card">
        <h2>Текущий цикл</h2>
        {cycle ? (
          <>
            <p className="muted">
              #{cycle.id} · {fmtDateTime(cycle.started_at)} → {fmtDateTime(cycle.ended_at)}
            </p>
            {cycle.summary && <p>{cycle.summary}</p>}
            {cycle.metrics && (
              <pre className="job-log" style={{ maxHeight: "10rem" }}>
                {JSON.stringify(cycle.metrics, null, 2)}
              </pre>
            )}
          </>
        ) : (
          <Empty text="Цикл ещё не запущен" />
        )}
      </div>

      <div className="card">
        <h2>По статусам вакансий</h2>
        {v && Object.keys(v.by_status).length > 0 ? (
          <div className="chip-row">
            {Object.entries(v.by_status).map(([status, count]) => (
              <span key={status} className="badge">
                {status}: {count}
              </span>
            ))}
          </div>
        ) : (
          <Empty text="Нет данных" />
        )}
      </div>

      <div className="card">
        <h2>По источникам</h2>
        {bySourceRows.length > 0 ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>Источник</th>
                  <th>Вакансий</th>
                  <th>Исследовано</th>
                  <th>Топ-10</th>
                  <th>Откликов</th>
                  <th>Приглашений</th>
                  <th>Отказов</th>
                  <th>Конверсия</th>
                </tr>
              </thead>
              <tbody>
                {bySourceRows.map((row) => (
                  <tr key={row.source}>
                    <td>
                      <SourceBadge source={row.source} />
                    </td>
                    <td>{row.vac?.total ?? 0}</td>
                    <td>{row.vac?.researched ?? 0}</td>
                    <td>{row.vac?.top10 ?? 0}</td>
                    <td>{row.app?.total ?? 0}</td>
                    <td>{row.app?.invitations ?? 0}</td>
                    <td>{row.app?.rejections ?? 0}</td>
                    <td>{row.app ? `${(row.app.conversion * 100).toFixed(1)}%` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty text="Нет данных" />
        )}
      </div>

      <div className="card">
        <h2>Последние джобы</h2>
        {jobs.length > 0 ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Тип</th>
                  <th>Статус</th>
                  <th>Создан</th>
                  <th>Окончен</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td>{j.id}</td>
                    <td>{j.type}</td>
                    <td>
                      <StatusBadge status={j.status} />
                    </td>
                    <td>{fmtDateTime(j.created_at)}</td>
                    <td>{fmtDateTime(j.finished_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty text="Джобы ещё не запускались" />
        )}
      </div>
    </>
  );
}
