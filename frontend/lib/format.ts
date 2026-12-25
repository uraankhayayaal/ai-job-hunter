/** Форматирование дат и маппинг статусов на цвета бейджей. */

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("ru-RU", { year: "numeric", month: "2-digit", day: "2-digit" });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ru-RU", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

const STATUS_COLORS: Record<string, string> = {
  // вакансии
  "не просмотрена": "",
  "проанализирована": "badge-accent",
  "рассматриваю": "badge-warning",
  "отклик": "badge-accent",
  "ответ": "badge-warning",
  "собеседование": "badge-warning",
  "оффер": "badge-success",
  "отказ": "badge-danger",
  "закрыта": "badge-danger",
  // отклики
  "отправлен": "badge-accent",
  "просмотрен": "badge-accent",
  "приглашение": "badge-warning",
  // джобы
  queued: "badge-accent",
  running: "badge-warning",
  done: "badge-success",
  failed: "badge-danger",
  needs_captcha: "badge-danger",
};

export function statusClass(status: string | null | undefined): string {
  if (!status) return "";
  return STATUS_COLORS[status] ?? "";
}

export function relevanceClass(relevance: string | null | undefined): string {
  switch (relevance) {
    case "высокая":
      return "badge-success";
    case "средняя":
      return "badge-warning";
    case "низкая":
      return "badge-danger";
    default:
      return "";
  }
}
