"use client";

import { Suspense, useState, type FormEvent } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { api, ApiError } from "@/lib/api";

/** Шаг 1: запрос ссылки на email. */
function RequestStep() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.requestPasswordReset(email);
      setSent(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось отправить запрос");
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    return (
      <div className="auth-wrap">
        <div className="auth-card">
          <h1>Проверьте почту</h1>
          <p className="sub">Восстановление пароля</p>
          <div className="form-ok">
            Если аккаунт с адресом {email} существует, мы отправили письмо со ссылкой
            для смены пароля.
          </div>
          <p className="muted">
            Не пришло? Проверьте спам или <Link href="/login">вернитесь ко входу</Link>.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={onSubmit}>
        <h1>Восстановление пароля</h1>
        <p className="sub">Укажите email — отправим ссылку для смены пароля</p>
        {error && <div className="form-error">{error}</div>}
        <div className="field">
          <label htmlFor="email">Email</label>
          <input
            id="email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </div>
        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? "Отправляем…" : "Отправить ссылку"}
        </button>
        <p className="muted" style={{ marginTop: "1rem" }}>
          Вспомнили пароль? <Link href="/login">Войти</Link>
        </p>
      </form>
    </div>
  );
}

/** Шаг 2: смена пароля по токену из ссылки. */
function ConfirmStep({ token }: { token: string }) {
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (password !== password2) {
      setError("Пароли не совпадают");
      return;
    }
    if (password.length < 8) {
      setError("Пароль — минимум 8 символов");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.confirmPasswordReset(token, password);
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сменить пароль");
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div className="auth-wrap">
        <div className="auth-card">
          <h1>Пароль изменён</h1>
          <p className="sub">Восстановление пароля</p>
          <div className="form-ok">Пароль успешно изменён. Теперь можно войти.</div>
          <Link href="/login" className="btn btn-primary btn-block">
            Войти
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={onSubmit}>
        <h1>Новый пароль</h1>
        <p className="sub">Придумайте новый пароль для аккаунта</p>
        {error && <div className="form-error">{error}</div>}
        <div className="field">
          <label htmlFor="password">Пароль</label>
          <input
            id="password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            minLength={8}
          />
          <div className="hint">Минимум 8 символов</div>
        </div>
        <div className="field">
          <label htmlFor="password2">Повторите пароль</label>
          <input
            id="password2"
            type="password"
            autoComplete="new-password"
            value={password2}
            onChange={(e) => setPassword2(e.target.value)}
            required
          />
        </div>
        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? "Сменяем…" : "Сменить пароль"}
        </button>
      </form>
    </div>
  );
}

function ResetPasswordForm() {
  const searchParams = useSearchParams();
  const token = searchParams.get("token");
  return token ? <ConfirmStep token={token} /> : <RequestStep />;
}

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <div className="auth-wrap">
          <div className="loading-block">
            <span className="spinner" /> Загружаем…
          </div>
        </div>
      }
    >
      <ResetPasswordForm />
    </Suspense>
  );
}
