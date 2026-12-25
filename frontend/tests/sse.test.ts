import { afterEach, describe, expect, it, vi } from "vitest";
import { streamJobEvents, TERMINAL_EVENTS } from "@/lib/sse";
import type { JobEvent } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  getTokens: () => ({ access: "test-token", refresh: null }),
}));

interface SSEFixture {
  id?: number;
  event: string;
  data: unknown;
}

function sseStream(events: SSEFixture[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  let i = 0;
  return new ReadableStream({
    pull(controller) {
      if (i < events.length) {
        const e = events[i++];
        const block = `id: ${e.id ?? 0}\nevent: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`;
        controller.enqueue(encoder.encode(block));
      } else {
        controller.close();
      }
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("TERMINAL_EVENTS", () => {
  it("done/failed/needs_captcha — терминальные, остальное — нет", () => {
    expect(TERMINAL_EVENTS.has("done")).toBe(true);
    expect(TERMINAL_EVENTS.has("failed")).toBe(true);
    expect(TERMINAL_EVENTS.has("needs_captcha")).toBe(true);
    expect(TERMINAL_EVENTS.has("search")).toBe(false);
    expect(TERMINAL_EVENTS.has("created")).toBe(false);
  });
});

describe("streamJobEvents", () => {
  it("парсит блоки SSE и вызывает onEvent по порядку", async () => {
    const events: SSEFixture[] = [
      { id: 1, event: "created", data: {} },
      { id: 2, event: "search", data: { resume: "R1" } },
      { id: 3, event: "done", data: { result: { ok: true } } },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(sseStream(events), { status: 200 })),
    );
    const seen: JobEvent[] = [];
    await streamJobEvents(7, "http://api/jobs/7/events", (ev) => seen.push(ev), new AbortController().signal);
    expect(seen.map((e) => e.event)).toEqual(["created", "search", "done"]);
    expect(seen[0].id).toBe("1");
    expect(seen[1].data).toEqual({ resume: "R1" });
    expect(seen[2].data).toEqual({ result: { ok: true } });
  });

  it("передаёт Bearer-токен и Accept: text/event-stream", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(sseStream([]), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await streamJobEvents(1, "http://api/jobs/1/events", () => {}, new AbortController().signal);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer test-token");
    expect(headers.Accept).toBe("text/event-stream");
  });

  it("бросает ошибку при не-ok ответе", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("err", { status: 500 })));
    await expect(
      streamJobEvents(1, "http://api", () => {}, new AbortController().signal),
    ).rejects.toThrow("SSE: HTTP 500");
  });

  it("невалидный JSON в data → { raw }", async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode("id: 5\nevent: failed\ndata: not-json\n\n"));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream, { status: 200 })));
    const seen: JobEvent[] = [];
    await streamJobEvents(1, "http://api", (ev) => seen.push(ev), new AbortController().signal);
    expect(seen).toHaveLength(1);
    expect(seen[0].event).toBe("failed");
    expect(seen[0].data).toEqual({ raw: "not-json" });
  });
});
