"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { BillingSubscription, BillingUsage, TokenPackage } from "@/lib/types";
import { fmtDate } from "@/lib/format";
import { Empty, Loading } from "@/components/ui";
import { redirectTo } from "@/lib/redirect";

export function BillingPanel() {
  const [sub, setSub] = useState<BillingSubscription | null>(null);
  const [usage, setUsage] = useState<BillingUsage | null>(null);
  const [packages, setPackages] = useState<TokenPackage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const [s, u, p] = await Promise.all([
        api.getSubscription(),
        api.getUsage().catch(() => null),
        api.getPackages().catch(() => ({ packages: [] as TokenPackage[] })),
      ]);
      setSub(s);
      setUsage(u);
      setPackages(p.packages);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось загрузить данные");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // После возврата с оплаты (ЮKassa → return_url) обновляем статус:
  // вебхук может прийти с небольшой задержкой.
  useEffect(() => {
    function onVisible() {
      if (document.visibilityState === "visible") load();
    }
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [load]);

  async function buyPro() {
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.subscribePro();
      if (res.already_pro) {
        setMsg({ ok: true, text: "Pro уже активна" });
        await load();
        return;
      }
      if (!res.confirmation_url) {
        throw new Error("ссылка на оплату не возвращена");
      }
      setMsg({ ok: true, text: "Перенаправляем на оплату…" });
      redirectTo(res.confirmation_url);
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось создать платёж" });
    } finally {
      setBusy(false);
    }
  }

  async function buyPackage(pkg: TokenPackage) {
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.topupTokens(pkg.id);
      if (!res.confirmation_url) {
        throw new Error("ссылка на оплату не возвращена");
      }
      setMsg({ ok: true, text: "Перенаправляем на оплату…" });
      redirectTo(res.confirmation_url);
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Не удалось создать платёж" });
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Loading text="Загружаем тариф…" />;
  if (error && !sub) return <div className="form-error">{error}</div>;

  const isPro = sub?.tier === "pro";
  const isSelfHost = sub?.billing_enabled === false;

  return (
    <>
      <div className="card">
        <h2>Тариф</h2>
        {sub && (
          <div className="chip-row" style={{ marginBottom: "1rem" }}>
            <span
              className={`badge ${
                isSelfHost ? "badge-success" : isPro ? "badge-success" : "badge-warning"
              }`}
            >
              {isSelfHost ? "Self-host" : isPro ? "Pro" : "Trial"}
            </span>
            <span className={`badge ${sub.active ? "badge-success" : "badge-danger"}`}>
              {sub.active ? "активен" : "истёк"}
            </span>
            <span className="badge">
              резюме: {sub.resume_count}/{sub.max_resumes === null ? "∞" : sub.max_resumes}
            </span>
            <span className="badge">
              баланс токенов: {sub.token_balance.toLocaleString("ru-RU")}
            </span>
          </div>
        )}
        {sub && isSelfHost && (
          <p className="muted">Self-host (open-core): безлимит по резюме и времени, оплаты нет</p>
        )}
        {sub && !isSelfHost && !isPro && (
          <p className="muted">Trial до {fmtDate(sub.trial_ends_at)} · 1 резюме · 1 день</p>
        )}
        {sub && !isSelfHost && isPro && sub.pro_started_at && (
          <p className="muted">Pro с {fmtDate(sub.pro_started_at)} · безлимит по времени</p>
        )}
        {sub && !isSelfHost && !isPro && (
          <button className="btn btn-primary" onClick={buyPro} disabled={busy}>
            {busy
              ? "Создаём платёж…"
              : `Перейти на Pro — ${sub.pro_price_rub.toLocaleString("ru-RU")} ₽`}
          </button>
        )}
        {usage && (
          <p className="muted" style={{ marginTop: "0.75rem" }}>
            Использование: {usage.cycles} циклов · {usage.applications} откликов ·{" "}
            {usage.llm_tokens.toLocaleString("ru-RU")} токенов LLM
          </p>
        )}
      </div>

      {!isSelfHost && (
        <div className="card">
          <h2>Топ-апы токенов</h2>
          {packages.length > 0 ? (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Пакет</th>
                    <th>Токенов</th>
                    <th>Цена</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {packages.map((pkg) => (
                    <tr key={pkg.id}>
                      <td>{pkg.id}</td>
                      <td>{pkg.tokens.toLocaleString("ru-RU")}</td>
                      <td>{pkg.price_rub.toLocaleString("ru-RU")} ₽</td>
                      <td>
                        <button
                          className="btn btn-sm"
                          onClick={() => buyPackage(pkg)}
                          disabled={busy}
                        >
                          Купить
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty text="Пакеты недоступны" />
          )}
          <p className="muted" style={{ marginTop: "0.75rem" }}>
            Токены списываются при запуске циклов с дефолтной моделью платформы.
          </p>
        </div>
      )}

      {error && <div className="form-error">{error}</div>}
      {msg && <div className={msg.ok ? "form-ok" : "form-error"}>{msg.text}</div>}
      <button className="btn" onClick={load}>
        Обновить
      </button>
    </>
  );
}
