"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";

/**
 * Баннер «Сессия hh.ru истекла» в ЛК (этап 4).
 *
 * Показывается, когда пользователь подключён к hh.ru, но сессия в браузере
 * истекла (пробник GET /hh/session -> logged_in=false). При logged_in=null
 * (нет браузера/CDP) и true (сессия жива) баннер не показывается.
 * Пробник делается один раз при монтировании LK-лейаута.
 */
export function HHSessionBanner() {
  const [expired, setExpired] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const conn = await api.getHHConnection();
        if (!conn.connected) return; // не подключён — баннер не показываем
        const s = await api.getHHSession();
        if (!cancelled) setExpired(s.logged_in === false);
      } catch {
        // сбой (нет браузера/CDP, нет токена) — баннер не показываем
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (!expired) return null;

  return (
    <div className="hh-session-banner" role="alert">
      <span>
        Сессия hh.ru истекла — войдите заново (Настройки → hh.ru → noVNC) и
        повторите операцию.
      </span>
      <Link href="/lk/settings" className="btn btn-sm">
        В настройки
      </Link>
    </div>
  );
}
