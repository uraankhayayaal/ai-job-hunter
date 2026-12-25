import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import ResetPasswordPage from "@/app/reset-password/page";
import { api, ApiError } from "@/lib/api";

// next/navigation: useSearchParams возвращает управляемые параметры
const spRef = vi.hoisted(() => ({ current: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => spRef.current,
}));

vi.mock("next/link", () => ({
  default: (props: { children?: React.ReactNode; href: string; className?: string }) =>
    React.createElement("a", { href: props.href, className: props.className }, props.children),
}));

// api-методы мокаем, ApiError оставляем реальным (instanceof в странице)
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: {
      requestPasswordReset: vi.fn(),
      confirmPasswordReset: vi.fn(),
    },
  };
});

beforeEach(() => {
  vi.clearAllMocks();
  spRef.current = new URLSearchParams();
});

describe("ResetPasswordPage", () => {
  it("без токена — форма запроса ссылки", async () => {
    render(<ResetPasswordPage />);
    expect(await screen.findByText("Восстановление пароля")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отправить ссылку" })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("запрос ссылки → api.requestPasswordReset + экран «Проверьте почту»", async () => {
    vi.mocked(api.requestPasswordReset).mockResolvedValue({ message: "Письмо отправлено" });
    render(<ResetPasswordPage />);
    await screen.findByText("Восстановление пароля");
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ссылку" }));
    await waitFor(() => {
      expect(api.requestPasswordReset).toHaveBeenCalledWith("user@example.com");
    });
    expect(await screen.findByText("Проверьте почту")).toBeInTheDocument();
  });

  it("ошибка API при запросе → сообщение об ошибке", async () => {
    vi.mocked(api.requestPasswordReset).mockRejectedValue(
      new ApiError(422, "validation", "Некорректный email"),
    );
    render(<ResetPasswordPage />);
    await screen.findByText("Восстановление пароля");
    // синтаксически валидный email, чтобы пройти HTML-валидацию; API отклонит сам
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "invalid@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ссылку" }));
    expect(await screen.findByText("Некорректный email")).toBeInTheDocument();
  });

  it("с токеном — форма нового пароля", async () => {
    spRef.current = new URLSearchParams("token=abc123");
    render(<ResetPasswordPage />);
    expect(await screen.findByText("Новый пароль")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сменить пароль" })).toBeInTheDocument();
    expect(screen.getByLabelText("Повторите пароль")).toBeInTheDocument();
  });

  it("смена пароля → api.confirmPasswordReset + экран «Пароль изменён»", async () => {
    spRef.current = new URLSearchParams("token=abc123");
    vi.mocked(api.confirmPasswordReset).mockResolvedValue({ message: "Пароль изменён" });
    render(<ResetPasswordPage />);
    await screen.findByText("Новый пароль");
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "new-password-123" } });
    fireEvent.change(screen.getByLabelText("Повторите пароль"), {
      target: { value: "new-password-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сменить пароль" }));
    await waitFor(() => {
      expect(api.confirmPasswordReset).toHaveBeenCalledWith("abc123", "new-password-123");
    });
    expect(await screen.findByText("Пароль изменён")).toBeInTheDocument();
  });

  it("несовпадающие пароли → ошибка без вызова API", async () => {
    spRef.current = new URLSearchParams("token=abc123");
    render(<ResetPasswordPage />);
    await screen.findByText("Новый пароль");
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "password-12345" } });
    fireEvent.change(screen.getByLabelText("Повторите пароль"), {
      target: { value: "different-12345" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сменить пароль" }));
    expect(await screen.findByText("Пароли не совпадают")).toBeInTheDocument();
    expect(api.confirmPasswordReset).not.toHaveBeenCalled();
  });

  it("короткий пароль → ошибка без вызова API", async () => {
    spRef.current = new URLSearchParams("token=abc123");
    render(<ResetPasswordPage />);
    await screen.findByText("Новый пароль");
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Повторите пароль"), { target: { value: "short" } });
    fireEvent.click(screen.getByRole("button", { name: "Сменить пароль" }));
    expect(await screen.findByText("Пароль — минимум 8 символов")).toBeInTheDocument();
    expect(api.confirmPasswordReset).not.toHaveBeenCalled();
  });

  it("недействительный токен → ошибка от API", async () => {
    spRef.current = new URLSearchParams("token=bad-token");
    vi.mocked(api.confirmPasswordReset).mockRejectedValue(
      new ApiError(400, "invalid_token", "Недействительный или просроченный токен"),
    );
    render(<ResetPasswordPage />);
    await screen.findByText("Новый пароль");
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "new-password-123" } });
    fireEvent.change(screen.getByLabelText("Повторите пароль"), {
      target: { value: "new-password-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сменить пароль" }));
    expect(await screen.findByText("Недействительный или просроченный токен")).toBeInTheDocument();
  });
});
