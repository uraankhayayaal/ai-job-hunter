import type { Plugin } from "@opencode-ai/plugin";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

// Browser tools that can lead to sending an application (отклик) on a vacancy page.
const APPLY_TOOLS = new Set([
  "playwright_browser_click",
  "playwright_browser_type",
  "playwright_browser_fill_form",
  "playwright_browser_select_option",
  "playwright_browser_run_code_unsafe",
]);

// Case-insensitive markers that a browser action is about to submit an application.
const APPLY_MARKERS = ["отклик", "apply", "отправить", "submit", "сопроводитель", "cover letter"];

// data/*.csv files with a known schema in scripts/validate_data.py.
const KNOWN_CSV = new Set(["vacancies.csv", "applications.csv", "vacancies_research.csv"]);

function applyIntent(args: unknown): boolean {
  if (!args || typeof args !== "object") return false;
  const a = args as Record<string, unknown>;
  const parts: string[] = [];
  for (const k of ["element", "target", "text", "code", "promptText", "values"]) {
    const v = a[k];
    if (typeof v === "string") parts.push(v);
    else if (Array.isArray(v)) parts.push(...v.filter((x): x is string => typeof x === "string"));
  }
  const hay = parts.join(" ").toLowerCase();
  return APPLY_MARKERS.some((m) => hay.includes(m));
}

function runPy(base: string, script: string, args: string[]) {
  const full = path.join(base, script);
  if (!existsSync(full)) return { ok: false, exitCode: -1, stdout: "", stderr: "missing " + full };
  try {
    const r = spawnSync("python3", [full, ...args], { encoding: "utf-8", timeout: 30000 });
    return { ok: true, exitCode: r.status ?? -1, stdout: r.stdout ?? "", stderr: r.stderr ?? "" };
  } catch (e) {
    return { ok: false, exitCode: -1, stdout: "", stderr: String(e) };
  }
}

function asJson(s: string): any {
  try {
    return JSON.parse(s);
  } catch {
    return null;
  }
}

export const HhGuardrails: Plugin = async ({ worktree, directory }) => {
  const base = worktree || directory || process.cwd();
  const vacancyBySession = new Map<string, string>();

  return {
    "tool.execute.before": async (input, output) => {
      const args = (output.args ?? {}) as Record<string, unknown>;

      // Track the current vacancy per session from navigation to hh.ru/vacancy/{id}.
      if (input.tool === "playwright_browser_navigate") {
        const url = typeof args.url === "string" ? args.url : "";
        const m = url.match(/hh\.ru\/vacancy\/(\d+)/);
        if (m) vacancyBySession.set(input.sessionID, m[1]);
        else vacancyBySession.delete(input.sessionID);
        return;
      }

      const vacancyId = vacancyBySession.get(input.sessionID);
      if (!vacancyId || !APPLY_TOOLS.has(input.tool) || !applyIntent(args)) return;

      const r = runPy(base, "scripts/guard_check.py", ["--vacancy-id", vacancyId, "--json"]);
      const j = asJson(r.stdout);
      if (r.ok && r.exitCode === 0) return; // allowed

      if (j && j.status === "blocked") {
        const checks = (j.summary?.checks ?? {}) as Record<
          string,
          { passed: boolean; reason: string | null }
        >;
        const reasons = Object.entries(checks)
          .filter(([, v]) => !v.passed)
          .map(([k, v]) => `${k}: ${v.reason ?? ""}`)
          .join("; ");
        throw new Error(
          `[hh-guardrails] ОТКЛИК ЗАБЛОКИРОВАН (вакансия ${vacancyId}): ${
            reasons || "см. scripts/guard_check.py"
          }. Не отправляй отклик.`,
        );
      }

      // The guard could not make a definitive call (script error / unexpected status).
      // Fail open but warn: the hh-apply skill already requires running guard_check.py
      // manually before applying, so the primary defense stays intact.
      console.warn(
        `[hh-guardrails] guard_check.py не вынес вердикт (exit=${r.exitCode}); плагин не блокирует. ` +
          `Проверь вручную: python3 scripts/guard_check.py --vacancy-id ${vacancyId} --json`,
      );
    },

    "tool.execute.after": async (input, output) => {
      if (input.tool !== "edit" && input.tool !== "write") return;
      const filePath = (input.args as Record<string, unknown> | undefined)?.filePath;
      if (typeof filePath !== "string") return;
      const abs = path.isAbsolute(filePath) ? filePath : path.resolve(base, filePath);
      const rel = path.relative(base, abs);
      if (!rel.startsWith("data" + path.sep)) return;
      const fname = path.basename(abs);
      if (!KNOWN_CSV.has(fname)) return;

      const r = runPy(base, "scripts/validate_data.py", ["--files", fname, "--json"]);
      const j = asJson(r.stdout);
      if (r.ok && r.exitCode === 0) return; // valid

      const detail = j
        ? `${j.status}: ${[...(j.errors ?? []), ...(j.warnings ?? [])].join("; ")}`
        : `exit=${r.exitCode} ${r.stderr || r.stdout}`;
      output.output = `${output.output}\n\n[hh-guardrails] validate_data.py по ${fname}: ${detail}. Проверь целостность data/${fname}.`;
    },
  };
};
