"use client";

import { useEffect, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth";
import { HHSessionBanner } from "@/components/hh-session-banner";
import { Loading } from "@/components/ui";

const NAV = [
  { href: "/lk", label: "Дашборд" },
  { href: "/lk/vacancies", label: "Вакансии" },
  { href: "/lk/applications", label: "Отклики" },
  { href: "/lk/resumes", label: "Резюме" },
  { href: "/lk/billing", label: "Тариф и оплата" },
  { href: "/lk/settings", label: "Настройки" },
];

export default function LkLayout({ children }: { children: ReactNode }) {
  const { user, loading, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  if (loading || !user) return <Loading text="Проверка сессии…" />;

  function isActive(href: string): boolean {
    return href === "/lk" ? pathname === "/lk" : pathname.startsWith(href);
  }

  return (
    <div className="lk-shell">
      <aside className="lk-sidebar">
        <div className="lk-brand">ai-job-hunter</div>
        <nav className="lk-nav">
          {NAV.map((item) => (
            <Link key={item.href} href={item.href} className={isActive(item.href) ? "active" : ""}>
              {item.label}
            </Link>
          ))}
        </nav>
        <div className="lk-user">
          <span className="email" title={user.email}>
            {user.email}
          </span>
          <button
            className="btn btn-sm"
            onClick={() => {
              logout();
              router.replace("/login");
            }}
          >
            Выйти
          </button>
        </div>
      </aside>
      <main className="lk-content">
        <HHSessionBanner />
        {children}
      </main>
    </div>
  );
}
