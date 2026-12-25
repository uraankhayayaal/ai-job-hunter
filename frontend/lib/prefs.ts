/** Хелперы настроек: ключевые слова триажа по слотам (slot: kw1, kw2; slot2: …). */

export function parseKeywords(s: string): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const part of s.split(";")) {
    const t = part.trim();
    if (!t) continue;
    const idx = t.indexOf(":");
    if (idx === -1) continue;
    const slot = t.slice(0, idx).trim();
    const kws = t
      .slice(idx + 1)
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);
    if (slot && kws.length > 0) out[slot] = kws;
  }
  return out;
}

export function keywordsToString(kws: Record<string, string[]>): string {
  return Object.entries(kws ?? {})
    .map(([slot, list]) => `${slot}: ${(list ?? []).join(", ")}`)
    .join("; ");
}
