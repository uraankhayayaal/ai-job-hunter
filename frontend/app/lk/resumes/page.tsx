"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { ResumeSlot } from "@/lib/types";
import { Empty, Loading } from "@/components/ui";
import { ResumeSlotCard } from "@/components/resume-slot";

export default function ResumesPage() {
  const [slots, setSlots] = useState<ResumeSlot[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listResumes();
      setSlots(res.items);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось загрузить резюме");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <>
      <div className="page-head">
        <h1>Резюме</h1>
      </div>

      {error && <div className="form-error">{error}</div>}

      {loading ? (
        <Loading />
      ) : slots.length === 0 ? (
        <div className="card">
          <Empty text="Слоты резюме не найдены" />
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          {slots.map((s) => (
            <ResumeSlotCard key={s.slot} slot={s} onChanged={load} />
          ))}
        </div>
      )}
    </>
  );
}
