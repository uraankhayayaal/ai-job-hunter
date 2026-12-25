"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const CONFIRM_WORD = "УДАЛИТЬ";

export function SettingsAccount() {
  const { logout } = useAuth();
  const router = useRouter();
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const ready = confirm === CONFIRM_WORD;

  async function onDelete() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteAccount();
      logout();
      router.replace("/login");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось удалить аккаунт");
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>Аккаунт</h2>
      <p className="muted" style={{ margin: "0 0 0.75rem" }}>
        Удаление аккаунта необратимо: будут удалены все ваши данные — вакансии, отклики,
        резюме, настройки, биллинг и история (152-ФЗ, ст. 21).
      </p>
      {error && <div className="form-error">{error}</div>}
      <div className="form-row">
        <div className="field" style={{ flex: 1 }}>
          <label htmlFor="del-confirm">Введите «{CONFIRM_WORD}» для подтверждения</label>
          <input
            id="del-confirm"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            placeholder={CONFIRM_WORD}
            autoComplete="off"
          />
        </div>
        <div className="field" style={{ alignSelf: "flex-end" }}>
          <button
            className="btn btn-danger"
            onClick={onDelete}
            disabled={!ready || busy}
          >
            {busy ? "Удаляем…" : "Удалить аккаунт"}
          </button>
        </div>
      </div>
    </div>
  );
}
