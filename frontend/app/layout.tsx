import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ai-job-hunter",
  description: "AI-поиск работы: вакансии, отклики, резюме",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ru">
      <body>{children}</body>
    </html>
  );
}
