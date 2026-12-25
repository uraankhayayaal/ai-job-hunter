/** SSE-клиент для /jobs/{id}/events через fetch (EventSource не умеет заголовки). */
import { getTokens } from "./api";
import type { JobEvent } from "./types";

export const TERMINAL_EVENTS = new Set(["done", "failed", "needs_captcha"]);

function parseSSEBlock(raw: string): JobEvent | null {
  let id = "";
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith("id: ")) id = line.slice(4).trim();
    else if (line.startsWith("event: ")) event = line.slice(7).trim();
    else if (line.startsWith("data: ")) dataLines.push(line.slice(6));
  }
  if (dataLines.length === 0) return null;
  const dataStr = dataLines.join("\n");
  let data: Record<string, unknown> = {};
  try {
    data = JSON.parse(dataStr);
  } catch {
    data = { raw: dataStr };
  }
  return { id, event, data };
}

/**
 * Подписка на события джобы. Вызывает onEvent на каждом событии;
 * завершается при закрытии потока или abort.
 */
export async function streamJobEvents(
  jobId: number,
  url: string,
  onEvent: (ev: JobEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const { access } = getTokens();
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${access ?? ""}`,
      Accept: "text/event-stream",
    },
    signal,
    cache: "no-store",
  });
  if (!res.ok || !res.body) {
    throw new Error(`SSE: HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const ev = parseSSEBlock(block);
      if (ev) onEvent(ev);
    }
  }
}
