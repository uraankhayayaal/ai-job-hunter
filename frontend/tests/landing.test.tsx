import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Landing } from "@/components/landing";

const replaceMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
}));

const trackMock = vi.fn();
vi.mock("@/lib/analytics", () => ({
  trackEvent: (...args: unknown[]) => trackMock(...args),
}));

vi.mock("next/link", () => ({
  default: (props: { children?: React.ReactNode; href: string; className?: string; onClick?: (e: React.MouseEvent) => void }) =>
    React.createElement("a", { href: props.href, className: props.className, onClick: props.onClick }, props.children),
}));

let authState: { user: unknown; loading: boolean } = { user: null, loading: false };
vi.mock("@/lib/auth", () => ({
  useAuth: () => authState,
}));

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  replaceMock.mockClear();
  trackMock.mockClear();
  authState = { user: null, loading: false };
});

describe("Landing", () => {
  it("рендерит hero и секции", () => {
    render(<Landing />);
    expect(screen.getByRole("heading", { level: 1, name: /ИИ-поиск работы/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Как это работает" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Возможности" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Тарифы" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Частые вопросы" })).toBeInTheDocument();
  });

  it("отправляет page_view при монтировании", () => {
    render(<Landing />);
    expect(trackMock).toHaveBeenCalledWith("page_view", "/");
  });

  it("авторизованного пользователя редиректит в /lk", () => {
    authState = { user: { id: 1, email: "a@b.c" }, loading: false };
    render(<Landing />);
    expect(replaceMock).toHaveBeenCalledWith("/lk");
  });

  it("неавторизованного не редиректит", () => {
    authState = { user: null, loading: false };
    render(<Landing />);
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("FAQ: клик открывает ответ и шлёт faq_open", () => {
    render(<Landing />);
    const q = screen.getByRole("button", { name: /Это безопасно/ });
    expect(q).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(q);
    expect(q).toHaveAttribute("aria-expanded", "true");
    expect(trackMock).toHaveBeenCalledWith("faq_open", "/#faq");
    // повторный клик закрывает и НЕ шлёт событие
    const before = trackMock.mock.calls.length;
    fireEvent.click(q);
    expect(q).toHaveAttribute("aria-expanded", "false");
    expect(trackMock.mock.calls.length).toBe(before);
  });

  it("CTA «Начать бесплатно» шлёт cta_click", () => {
    render(<Landing />);
    fireEvent.click(screen.getByRole("link", { name: "Начать бесплатно" }));
    expect(trackMock).toHaveBeenCalledWith("cta_click", "/register");
  });
});
