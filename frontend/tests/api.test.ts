import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  api,
  apiGet,
  apiPost,
  clearTokens,
  getTokens,
  refreshSession,
  setTokens,
} from "@/lib/api";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("токены (localStorage)", () => {
  it("setTokens/getTokens/clearTokens", () => {
    expect(getTokens()).toEqual({ access: null, refresh: null });
    setTokens("a", "r");
    expect(getTokens()).toEqual({ access: "a", refresh: "r" });
    clearTokens();
    expect(getTokens()).toEqual({ access: null, refresh: null });
  });
});

describe("refreshSession", () => {
  it("false без refresh-токена", async () => {
    await expect(refreshSession()).resolves.toBe(false);
  });

  it("true при успехе и обновляет токены", async () => {
    setTokens("old", "valid-refresh");
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(200, { access_token: "new", refresh_token: "new-r" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await expect(refreshSession()).resolves.toBe(true);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/auth/refresh");
    expect(getTokens()).toEqual({ access: "new", refresh: "new-r" });
  });

  it("false при 401 на refresh", async () => {
    setTokens("old", "bad-refresh");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse(401, { error: { code: "invalid", message: "x" } })),
    );
    await expect(refreshSession()).resolves.toBe(false);
  });

  it("дедупликация: два параллельных вызова — один fetch", async () => {
    setTokens("old", "valid-refresh");
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(200, { access_token: "new", refresh_token: "new-r" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const [a, b] = await Promise.all([refreshSession(), refreshSession()]);
    expect(a).toBe(true);
    expect(b).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("doFetch (apiGet/apiPost)", () => {
  it("пишет Bearer и Content-Type", async () => {
    setTokens("tok", "ref");
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { ok: 1 }));
    vi.stubGlobal("fetch", fetchMock);
    await apiGet("/x");
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer tok");
    expect(headers["Content-Type"]).toBe("application/json");
  });

  it("401 → refresh → повтор с новым токеном", async () => {
    setTokens("expired", "valid-refresh");
    let mainCalls = 0;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes("/auth/refresh")) {
        return jsonResponse(200, { access_token: "new", refresh_token: "new-r" });
      }
      mainCalls++;
      if (mainCalls === 1) {
        return jsonResponse(401, { error: { code: "unauthorized", message: "expired" } });
      }
      const auth = (init?.headers as Record<string, string>).Authorization;
      return jsonResponse(200, { token: auth });
    });
    vi.stubGlobal("fetch", fetchMock);
    const res = await apiGet<{ token: string }>("/data");
    expect(res.token).toBe("Bearer new");
    expect(getTokens().access).toBe("new");
  });

  it("401 без refresh → ApiError(401)", async () => {
    setTokens("expired", "");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(401, { error: { code: "unauthorized", message: "expired" } }),
      ),
    );
    await expect(apiGet("/data")).rejects.toMatchObject({ status: 401, code: "unauthorized" });
  });

  it("404 → ApiError с code/message/details", async () => {
    setTokens("tok", "ref");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(404, { error: { code: "not_found", message: "нет", details: { id: 5 } } }),
      ),
    );
    try {
      await apiGet("/nope");
      throw new Error("should have thrown");
    } catch (e) {
      expect(e).toBeInstanceOf(ApiError);
      const err = e as ApiError;
      expect(err.status).toBe(404);
      expect(err.code).toBe("not_found");
      expect(err.message).toBe("нет");
      expect(err.details).toEqual({ id: 5 });
    }
  });

  it("204 → undefined", async () => {
    setTokens("tok", "ref");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(apiGet("/del")).resolves.toBeUndefined();
  });

  it("apiPost сериализует body в JSON", async () => {
    setTokens("tok", "ref");
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await apiPost("/auth/login", { email: "a@b.c", password: "x" });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ email: "a@b.c", password: "x" });
  });
});

describe("qs / маппинг top10", () => {
  it("top10 true → «да», false → «нет», undefined → без параметра", async () => {
    setTokens("tok", "ref");
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(jsonResponse(200, { items: [], total: 0 })));
    vi.stubGlobal("fetch", fetchMock);
    await api.listVacancies({ top10: true });
    expect(String(fetchMock.mock.calls[0][0])).toContain("top10=%D0%B4%D0%B0");
    await api.listVacancies({ top10: false });
    expect(String(fetchMock.mock.calls[1][0])).toContain("top10=%D0%BD%D0%B5%D1%82");
    await api.listVacancies({});
    expect(String(fetchMock.mock.calls[2][0])).not.toContain("top10");
  });
});
