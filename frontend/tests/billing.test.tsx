import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BillingPanel } from "@/components/billing";
import { api, ApiError } from "@/lib/api";
import { redirectTo } from "@/lib/redirect";
import type {
  BillingSubscription,
  BillingUsage,
  TokenPackage,
} from "@/lib/types";

vi.mock("@/lib/api", () => ({
  api: {
    getSubscription: vi.fn(),
    getUsage: vi.fn(),
    getPackages: vi.fn(),
    subscribePro: vi.fn(),
    topupTokens: vi.fn(),
  },
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      public code: string,
      message: string,
      public details?: unknown,
    ) {
      super(message);
      this.name = "ApiError";
    }
  },
}));

vi.mock("@/lib/redirect", () => ({
  redirectTo: vi.fn(),
}));

beforeEach(() => {
  vi.clearAllMocks();
});

const trialSub: BillingSubscription = {
  tier: "trial",
  trial_started_at: "2026-12-25T00:00:00Z",
  trial_ends_at: "2026-12-26T00:00:00Z",
  pro_started_at: null,
  pro_renews_at: null,
  status: "active",
  active: true,
  billing_enabled: true,
  max_resumes: 1,
  resume_count: 1,
  token_balance: 5000,
  pro_price_rub: 990,
};

const proSub: BillingSubscription = {
  ...trialSub,
  tier: "pro",
  trial_ends_at: null,
  pro_started_at: "2026-12-25T12:00:00Z",
  max_resumes: 10,
  resume_count: 3,
};

const selfHostSub: BillingSubscription = {
  tier: "pro",
  trial_started_at: null,
  trial_ends_at: null,
  pro_started_at: null,
  pro_renews_at: null,
  status: "active",
  active: true,
  billing_enabled: false,
  max_resumes: null,
  resume_count: 2,
  token_balance: 0,
  pro_price_rub: 0,
};

const usage: BillingUsage = {
  resumes: 1,
  cycles: 2,
  applications: 5,
  llm_tokens: 12000,
  token_balance: 5000,
  max_resumes: 1,
  active: true,
  billing_enabled: true,
};

const packages: TokenPackage[] = [
  { id: "small", tokens: 10000, price_rub: 290 },
  { id: "large", tokens: 100000, price_rub: 3490 },
];

function mockLoad(sub: BillingSubscription = trialSub) {
  vi.mocked(api.getSubscription).mockResolvedValue(sub);
  vi.mocked(api.getUsage).mockResolvedValue(usage);
  vi.mocked(api.getPackages).mockResolvedValue({ packages });
}

describe("BillingPanel", () => {
  it("рендерит trial-тариф: бейджи, лимиты, баланс, кнопка Pro с ценой", async () => {
    mockLoad();
    render(<BillingPanel />);
    expect(await screen.findByText("Тариф")).toBeInTheDocument();
    expect(screen.getByText("Trial")).toBeInTheDocument();
    expect(screen.getByText("активен")).toBeInTheDocument();
    expect(screen.getByText("резюме: 1/1")).toBeInTheDocument();
    expect(screen.getByText(/баланс токенов:/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Перейти на Pro/ })).toBeInTheDocument();
    expect(screen.getByText(/Использование: 2 циклов · 5 откликов/)).toBeInTheDocument();
  });

  it("рендерит про-тариф: без кнопки «Перейти на Pro»", async () => {
    mockLoad(proSub);
    render(<BillingPanel />);
    expect(await screen.findByText("Тариф")).toBeInTheDocument();
    expect(screen.getByText("Pro")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Перейти на Pro/ })).not.toBeInTheDocument();
    expect(screen.getByText("резюме: 3/10")).toBeInTheDocument();
  });

  it("рендерит self-host: безлимит, без кнопки Pro и без топ-апов", async () => {
    vi.mocked(api.getSubscription).mockResolvedValue(selfHostSub);
    vi.mocked(api.getUsage).mockResolvedValue({
      ...usage,
      billing_enabled: false,
      max_resumes: null,
    });
    vi.mocked(api.getPackages).mockResolvedValue({ packages: [] });
    render(<BillingPanel />);
    expect(await screen.findByText("Тариф")).toBeInTheDocument();
    expect(screen.getByText("Self-host")).toBeInTheDocument();
    expect(screen.getByText("резюме: 2/∞")).toBeInTheDocument();
    expect(
      screen.getByText("Self-host (open-core): безлимит по резюме и времени, оплаты нет"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Перейти на Pro/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Топ-апы токенов")).not.toBeInTheDocument();
  });

  it("клик «Перейти на Pro» → subscribePro + редирект на оплату", async () => {
    mockLoad();
    vi.mocked(api.subscribePro).mockResolvedValue({
      payment_id: "pay_1",
      amount_rub: 990,
      status: "pending",
      confirmation_url: "https://yookassa.test/pay/1",
    });
    render(<BillingPanel />);
    const btn = await screen.findByRole("button", { name: /Перейти на Pro/ });
    fireEvent.click(btn);
    expect(api.subscribePro).toHaveBeenCalledTimes(1);
    expect(await screen.findByText("Перенаправляем на оплату…")).toBeInTheDocument();
    expect(redirectTo).toHaveBeenCalledWith("https://yookassa.test/pay/1");
  });

  it("клик Pro при already_pro → «Pro уже активна», без редиректа", async () => {
    mockLoad();
    vi.mocked(api.subscribePro).mockResolvedValue({
      already_pro: true,
      subscription: proSub,
    });
    render(<BillingPanel />);
    const btn = await screen.findByRole("button", { name: /Перейти на Pro/ });
    fireEvent.click(btn);
    expect(await screen.findByText("Pro уже активна")).toBeInTheDocument();
    expect(redirectTo).not.toHaveBeenCalled();
  });

  it("клик «Купить» пакета → topupTokens(id) + редирект", async () => {
    mockLoad();
    vi.mocked(api.topupTokens).mockResolvedValue({
      payment_id: "pay_2",
      amount_rub: 290,
      status: "pending",
      confirmation_url: "https://yookassa.test/pay/2",
      package_id: "small",
      tokens: 10000,
    });
    render(<BillingPanel />);
    const btns = await screen.findAllByRole("button", { name: "Купить" });
    expect(btns).toHaveLength(2);
    fireEvent.click(btns[0]);
    expect(api.topupTokens).toHaveBeenCalledWith("small");
    await waitFor(() => expect(redirectTo).toHaveBeenCalledWith("https://yookassa.test/pay/2"));
  });

  it("ошибка API (ApiError) → сообщение об ошибке", async () => {
    vi.mocked(api.getSubscription).mockRejectedValue(
      new ApiError(503, "billing_not_configured", "платёжный шлюз не настроен"),
    );
    vi.mocked(api.getUsage).mockResolvedValue(usage);
    vi.mocked(api.getPackages).mockResolvedValue({ packages });
    render(<BillingPanel />);
    expect(await screen.findByText("платёжный шлюз не настроен")).toBeInTheDocument();
  });
});
