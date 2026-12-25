import { afterEach, describe, expect, it, vi } from "vitest";
import { trackEvent } from "@/lib/analytics";
import { API_URL } from "@/lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("trackEvent", () => {
  it("посылает event_type + path на /analytics/event", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    trackEvent("page_view", "/");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe(`${API_URL}/analytics/event`);
    expect(init.method).toBe("POST");
    expect(init.keepalive).toBe(true);
    const body = JSON.parse(String(init.body));
    expect(body).toEqual({ event_type: "page_view", path: "/" });
  });

  it("path по умолчанию — текущий pathname", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", "/onboarding");
    trackEvent("onboarding_step");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const body = JSON.parse(String(fetchMock.mock.calls[0][1].body));
    expect(body.path).toBe("/onboarding");
  });

  it("не бросает исключение при ошибке сети (fire-and-forget)", () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network down")));
    expect(() => trackEvent("cta_click", "/register")).not.toThrow();
  });

  it("не шлёт неизвестные типы событий", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    // @ts-expect-error — намеренно невалидный тип
    trackEvent("malicious_event", "/");
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
