import type { Metadata } from "next";
import { Landing } from "@/components/landing";

export const metadata: Metadata = {
  title: "JobHunter — ИИ-поиск работы на hh.ru на автопилоте",
  description:
    "Подключите hh.ru и свои ключи LLM — ИИ сам ищет релевантные вакансии, откликается выборочно и улучшает резюме по метрикам. Прозрачная аналитика, приватность, BYO-LLM.",
  keywords: [
    "поиск работы",
    "hh.ru",
    "резюме",
    "ИИ",
    "автоматизация",
    "отклики",
    "вакансии",
  ],
  openGraph: {
    title: "JobHunter — ИИ-поиск работы на hh.ru",
    description:
      "Непрерывный поиск релевантных вакансий, выборочные отклики, итеративное улучшение резюме по метрикам. BYO-LLM и приватность.",
    type: "website",
    locale: "ru_RU",
  },
  robots: { index: true, follow: true },
};

export default function HomePage() {
  return <Landing />;
}
