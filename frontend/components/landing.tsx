"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth";
import { trackEvent } from "@/lib/analytics";
import { Loading } from "@/components/ui";

const NAV = [
  { href: "#how", label: "Как это работает" },
  { href: "#features", label: "Возможности" },
  { href: "#pricing", label: "Тарифы" },
  { href: "#faq", label: "FAQ" },
];

const STEPS = [
  {
    title: "Подключите hh.ru",
    text: "Вставьте hash резюме из hh.ru. Пароли hh.ru не запрашиваем — только ссылку на резюме.",
  },
  {
    title: "Настройте ИИ",
    text: "Свои ключи LLM (BYO), вилка зарплаты, ключевые слова. Все данные — ваши.",
  },
  {
    title: "Получайте отклики",
    text: "ИИ ведёт цикл: поиск → триаж → отклики → аналитика. Прогресс — в реальном времени.",
  },
];

const FEATURES = [
  {
    title: "Непрерывный поиск",
    text: "Каждую неделю — свежие релевантные вакансии по вашим резюме, без ручного обхода.",
  },
  {
    title: "Умный триаж",
    text: "LLM оценивает соответствие и собирает топ-10 на каждое резюме по fit-скорингу.",
  },
  {
    title: "Осторожные отклики",
    text: "Только релевантные вакансии: кулдауны, повтор через месяц, исключённые компании.",
  },
  {
    title: "Итеративное резюме",
    text: "Правки по метрикам: просмотры, приглашения, ответы. Каждое изменение — с гипотезой.",
  },
  {
    title: "Прозрачная аналитика",
    text: "Графики по неделям и дням, динамика требований рынка, статистика откликов.",
  },
  {
    title: "Приватность",
    text: "BYO-LLM, зашифрованные ключи, self-hosted аналитика без IP, cookie и PII.",
  },
];

const FAQ = [
  {
    q: "Это безопасно для моего аккаунта hh.ru?",
    a: "Мы работаем через ваш браузер и ваш профиль. Пароли hh.ru не запрашиваем — только hash резюме. Отклики идут выборочно, с кулдаунами и лимитами, чтобы не «забивать» все вакансии подряд.",
  },
  {
    q: "Какие LLM поддерживаются?",
    a: "Любой OpenAI-совместимый провайдер (BYO): OpenAI, Anthropic, локальные модели через свой base_url. Ключ хранится зашифрованным и никуда не передаётся.",
  },
  {
    q: "Что происходит с моими данными?",
    a: "Данные хранятся в вашей базе. Аналитика — self-hosted, без IP, cookie и PII. Резюме не передаются третьим лицам, кроме hh.ru при отклике.",
  },
  {
    q: "Сколько это стоит?",
    a: "Базовый план — бесплатно и навсегда. Расширенные планы появятся позже; вы ничего не платите сейчас.",
  },
  {
    q: "Можно ли всё отключить?",
    a: "Да. Вы в любой момент можете остановить цикл, удалить данные и отключить hh.ru. Данные — ваши.",
  },
];

export function Landing() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [openFaq, setOpenFaq] = useState<number | null>(null);

  useEffect(() => {
    trackEvent("page_view", "/");
  }, []);

  useEffect(() => {
    if (!loading && user) router.replace("/lk");
  }, [user, loading, router]);

  if (loading) return <Loading text="Загрузка…" />;

  const cta = (e: React.MouseEvent, path: string) => {
    trackEvent("cta_click", path);
  };

  return (
    <div className="landing">
      <header className="landing-header">
        <Link href="/" className="landing-brand">
          JobHunter
        </Link>
        <nav className="landing-nav">
          {NAV.map((n) => (
            <a key={n.href} href={n.href}>
              {n.label}
            </a>
          ))}
          <span className="landing-nav-cta">
            <Link href="/login" className="btn btn-sm">
              Войти
            </Link>
            <Link
              href="/register"
              className="btn btn-sm btn-primary"
              onClick={(e) => cta(e, "/register")}
            >
              Начать
            </Link>
          </span>
        </nav>
      </header>

      <section className="landing-hero">
        <h1>ИИ-поиск работы на hh.ru — на автопилоте</h1>
        <p className="sub">
          Подключите hh.ru, задайте цели — и ИИ сам ищет релевантные вакансии,
          откликается и улучшает резюме по метрикам. Вы только принимаете
          решения.
        </p>
        <div className="landing-hero-actions">
          <Link
            href="/register"
            className="btn btn-primary"
            onClick={(e) => cta(e, "/register")}
          >
            Начать бесплатно
          </Link>
          <a href="#how" className="btn">
            Как это работает
          </a>
        </div>
        <p className="landing-hero-note">
          Без карты. Подключение hh.ru за пару минут.
        </p>
      </section>

      <section className="landing-section" id="how">
        <h2>Как это работает</h2>
        <p className="lead">
          Три шага от подключения до первых откликов. Весь цикл — автоматический,
          с прозрачным прогрессом.
        </p>
        <div className="landing-steps">
          {STEPS.map((s, i) => (
            <div className="landing-step" key={s.title}>
              <span className="n">{i + 1}</span>
              <h3>{s.title}</h3>
              <p>{s.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="landing-section" id="features">
        <h2>Возможности</h2>
        <p className="lead">
          Всё, что нужно для системного поиска работы: от поиска до аналитики.
        </p>
        <div className="landing-features">
          {FEATURES.map((f) => (
            <div className="landing-feature" key={f.title}>
              <h3>{f.title}</h3>
              <p>{f.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="landing-section" id="pricing">
        <h2>Тарифы</h2>
        <p className="lead">
          Начните бесплатно. Расширенные возможности — в Pro.
        </p>
        <div className="landing-pricing">
          <div className="landing-plan featured">
            <span className="name">Free</span>
            <div className="price">
              0 ₽ <small>/ 1 день</small>
            </div>
            <ul>
              <li>1 резюме (R1)</li>
              <li>100 000 токенов LLM</li>
              <li>Недельный цикл поиска</li>
              <li>Умный триаж и топ-10</li>
            </ul>
            <Link
              href="/register"
              className="btn btn-primary btn-block"
              onClick={(e) => cta(e, "/register")}
            >
              Начать
            </Link>
          </div>
          <div className="landing-plan">
            <span className="name">Pro</span>
            <div className="price">
              990 ₽ <small>/ мес</small>
            </div>
            <ul>
              <li>До 10 резюме</li>
              <li>Безлимит циклов и откликов</li>
              <li>1 000 000 токенов LLM + топ-апы</li>
              <li>Мульти-сурсность</li>
            </ul>
            <Link
              href="/register"
              className="btn btn-primary btn-block"
              onClick={(e) => cta(e, "/register")}
            >
              Перейти на Pro
            </Link>
          </div>
        </div>
      </section>

      <section className="landing-section" id="faq">
        <h2>Частые вопросы</h2>
        <p className="lead">Коротко о главном.</p>
        <div className="landing-faq">
          {FAQ.map((item, i) => (
            <div
              className={`landing-faq-item${openFaq === i ? " open" : ""}`}
              key={item.q}
            >
              <button
                className="landing-faq-q"
                onClick={() => {
                  setOpenFaq(openFaq === i ? null : i);
                  if (openFaq !== i) trackEvent("faq_open", "/#faq");
                }}
                aria-expanded={openFaq === i}
              >
                {item.q}
                <span className="chev">▾</span>
              </button>
              {openFaq === i && <div className="landing-faq-a">{item.a}</div>}
            </div>
          ))}
        </div>
      </section>

      <section className="landing-section landing-cta">
        <h2>Готовы автоматизировать поиск работы?</h2>
        <p>Подключите hh.ru и запустите первый цикл за 10 минут.</p>
        <Link
          href="/register"
          className="btn btn-primary"
          onClick={(e) => cta(e, "/register")}
        >
          Создать аккаунт
        </Link>
      </section>

      <footer className="landing-footer">
        <span>© 2026 JobHunter</span>
        <nav>
          <Link href="/tos">Условия использования</Link>
          <Link href="/help">Помощь</Link>
          <Link href="/login">Войти</Link>
        </nav>
      </footer>
    </div>
  );
}
