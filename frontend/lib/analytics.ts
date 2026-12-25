/** Privacy-аналитика: self-hosted, cookieless, без PII.
 *
 * Отправляет только event_type + path на public-эндпоинт /analytics/event.
 * Fire-and-forget: ошибки глотаются, не блокирует UI. Без cookie/IP/user_id.
 */
import { API_URL } from "./api";

export type AnalyticsEventType =
  | "page_view"
  | "cta_click"
  | "onboarding_step"
  | "onboarding_complete"
  | "faq_open";

const ALLOWED: ReadonlySet<string> = new Set<AnalyticsEventType>([
  "page_view",
  "cta_click",
  "onboarding_step",
  "onboarding_complete",
  "faq_open",
]);

/** Записать privacy-событие. Не бросает исключений (fire-and-forget). */
export function trackEvent(eventType: AnalyticsEventType, path?: string): void {
  if (typeof window === "undefined") return;
  if (!ALLOWED.has(eventType)) return;
  const body = JSON.stringify({
    event_type: eventType,
    path: path ?? window.location.pathname,
  });
  try {
    // keepalive — доживёт до навигации/закрытия вкладки
    void fetch(`${API_URL}/analytics/event`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      keepalive: true,
    }).catch(() => {
      /* тишина: аналитика не должна ломать UI */
    });
  } catch {
    /* тишина */
  }
}
