"""Headless-цикл поиска работы (без агента): поиск → fetch → классификация → топ-10.

Композиция готовых core-функций в памяти (без промежуточных файлов):
  source.search → triage_resume → source.fetch_details → pool_phase
  → классификация (LLM API или детерминированный режим по keyword-score)
  → research_phase → pick_top10.

Мульти-сурсность: run_cycle принимает источник или список источников; каждый
источник прогоняет свой пайплайн по каждому резюме, метрики агрегируются
(`by_source` — по источникам), топ-10 отбирается единым pick() по всем
источникам сразу. Без apply (отклики — отдельный шаг по сигналу). Возвращает
JSON-отчёт (сериализуемый dict). Ошибка одного источника/резюме (SourceError)
не прерывает остальные.
CLI — main() (демо-пользователь): собирает Workspace + JobSource + LLM из
аргументов/конфига и печатает JSON-отчёт.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from typing import Any

from core.apply_triage import pool_phase, research_phase
from core.dates import today_str
from core.llm.tasks import LLM, classify_vacancies
from core.pick_top10 import pick
from core.roles import list_slots
from core.sources.base import CaptchaError, JobSource, SourceError
from core.storage.base import Storage
from core.triage_vacancies import triage_resume
from core.workspace import Workspace

OnStep = Callable[[str, str | None, dict], None]

DEFAULT_TOP = 10
DEFAULT_BATCH = 10


def _resume_context(source: JobSource, resume: str) -> str:
    """Текст резюме для контекста LLM (если источник его предоставляет)."""
    if not source.capabilities.get("resume"):
        return ""
    try:
        return source.resume_text(resume)
    except Exception:
        return ""


def _deterministic_classified(triage: dict, details_by_id: dict[str, dict]) -> list[dict]:
    """Детерминированная «классификация» по keyword-score (без LLM).

    Только для собранных деталей (как LLM-путь); fit_score = score (1..10),
    relevance по порогам score (>=4 высокая, >=2 средняя, иначе низкая).
    """
    out: list[dict] = []
    for c in triage.get("candidates", []):
        vid = str(c.get("id", "")).strip()
        if not vid or vid not in details_by_id:
            continue
        score = int(c.get("score", 0) or 0)
        fit = max(1, min(10, score))
        if score >= 4:
            relevance = "высокая"
        elif score >= 2:
            relevance = "средняя"
        else:
            relevance = "низкая"
        out.append({
            "id": vid,
            "req_common": "",
            "req_key": "",
            "req_niche": "",
            "relevance": relevance,
            "important": "",
            "fit_score": fit,
        })
    return out


def _cycle_resume(
    ws: Workspace,
    source: JobSource,
    llm: LLM | None,
    resume: str,
    top: int,
    batch_size: int,
    state: dict,
    excluded: list[dict],
    resumes_data: dict,
    storage: Storage | None = None,
    on_step: OnStep | None = None,
    do_pick: bool = True,
) -> dict:
    """Один проход по резюме-слоту: search→triage→fetch→pool→classify→research.

    Топ-10 выбирает вызывающий (run_cycle — единым pick() по всем источникам);
    do_pick=True — для прямых вызовов (один источник).
    """
    cfg = ws.config
    store = storage or ws.storage

    def emit(step: str, payload: dict | None = None) -> None:
        if on_step is not None:
            on_step(step, resume, {**(payload or {}), "source": source.name})

    emit("search")
    items = source.search(resume)
    triage = triage_resume(items, resume, cfg, state, excluded, resumes_data)
    fetch_queue = triage["fetch_queue"]
    emit("triage", {
        "excluded": len(triage["excluded"]),
        "candidates": len(triage["candidates"]),
        "fetch_queue": len(fetch_queue),
    })

    emit("fetch")
    details = source.fetch_details(fetch_queue) if fetch_queue else []
    details_by_id = {str(d.get("id", "")).strip(): d for d in details}

    emit("pool")
    created, updated, excl_marked = pool_phase(triage, resume, store,
                                               source_name=source.name)

    emit("classify")
    if llm is not None and llm.enabled:
        ctx = _resume_context(source, resume)
        classified, skipped = classify_vacancies(details, llm, ctx, resume, batch_size)
    else:
        classified, skipped = _deterministic_classified(triage, details_by_id), []

    triage_by_id = {
        str(it.get("id", "")).strip(): it
        for it in triage.get("excluded", []) + triage.get("candidates", [])
    }
    emit("research")
    research_n = research_phase(classified, details_by_id, triage_by_id, resume, store,
                                source_name=source.name)

    result: dict[str, Any] = {
        "search_total": len(items),
        "triage": {
            "excluded": len(triage["excluded"]),
            "candidates": len(triage["candidates"]),
            "fetch_queue": len(fetch_queue),
        },
        "fetched": len(details),
        "pool": {"created": created, "updated": updated, "excluded_marked": excl_marked},
        "classified": len(classified),
        "skipped": len(skipped),
        "research": research_n,
    }
    if do_pick:
        emit("top10")
        result["top10"] = pick(resume, top, store)
    return result


def _aggregate_resume(by_source: dict[str, dict]) -> dict:
    """Суммарные метрики резюме по источникам (сумма счётчиков)."""
    agg: dict[str, Any] = {
        "search_total": 0,
        "triage": {"excluded": 0, "candidates": 0, "fetch_queue": 0},
        "fetched": 0,
        "pool": {"created": 0, "updated": 0, "excluded_marked": 0},
        "classified": 0,
        "skipped": 0,
        "research": 0,
    }
    for m in by_source.values():
        agg["search_total"] += int(m.get("search_total") or 0)
        t = m.get("triage") or {}
        for k in ("excluded", "candidates", "fetch_queue"):
            agg["triage"][k] += int(t.get(k) or 0)
        agg["fetched"] += int(m.get("fetched") or 0)
        p = m.get("pool") or {}
        for k in ("created", "updated", "excluded_marked"):
            agg["pool"][k] += int(p.get(k) or 0)
        agg["classified"] += int(m.get("classified") or 0)
        agg["skipped"] += int(m.get("skipped") or 0)
        agg["research"] += int(m.get("research") or 0)
    return agg


def run_cycle(
    ws: Workspace,
    source: JobSource | Sequence[JobSource],
    llm: LLM | None = None,
    resumes: tuple[str, ...] | None = None,
    top: int | None = None,
    storage: Storage | None = None,
    on_step: OnStep | None = None,
) -> dict:
    """Полный headless-цикл по списку резюме-слотов (None -> все активные слоты).
    Возвращает JSON-отчёт.

    source — источник или список источников (мульти-сурсность): каждый
    источник прогоняет пайплайн по каждому резюме, метрики агрегируются
    (`by_source` — по источникам), топ-10 — единый pick() по всем источникам.
    storage — общий SqlStorage (например, на shared-движке раннера); по
    умолчанию ws.storage. on_step(step, resume_slot, payload) — колбэк прогресса
    (SSE-события job_events); CaptchaError пробрасывается вверх (глобальный стоп).
    """
    cfg = ws.config
    store = storage or ws.storage
    excluded = store.load_excluded_companies()
    resumes_data = store.load_resumes()

    sources = [source] if isinstance(source, JobSource) else list(source)
    if not sources:
        raise ValueError("run_cycle: пустой список источников")

    if resumes is None:
        resumes = tuple(list_slots(resumes_data, cfg))
    if top is None:
        top = int(cfg.get("applications", {}).get("top_n_per_resume", DEFAULT_TOP))
    batch_size = int(cfg.get("research", {}).get("batch_size", DEFAULT_BATCH))

    source_names = [s.name for s in sources]
    report: dict[str, Any] = {
        "generated": today_str(),
        "source": ",".join(source_names),
        "sources": source_names,
        "llm_enabled": bool(llm is not None and getattr(llm, "enabled", False)),
        "resumes": {},
    }

    per_source: dict[str, dict[str, dict]] = {r: {} for r in resumes}
    for src in sources:
        for resume in resumes:
            try:
                res = _cycle_resume(
                    ws, src, llm, resume, top, batch_size,
                    store.load_state(), excluded, resumes_data,
                    storage=store, on_step=on_step, do_pick=False,
                )
            except CaptchaError:
                raise
            except SourceError as exc:
                per_source[resume][src.name] = {"error": str(exc)}
                if on_step is not None:
                    on_step("error", resume, {"error": str(exc), "source": src.name})
                continue
            per_source[resume][src.name] = res

    for resume in resumes:
        metrics = per_source.get(resume, {})
        if not metrics:
            continue
        ok = {k: v for k, v in metrics.items() if "error" not in v}
        if not ok:
            # все источники упали на этом резюме
            if len(metrics) == 1:
                report["resumes"][resume] = next(iter(metrics.values()))
            else:
                report["resumes"][resume] = {
                    "error": "; ".join(f"{k}: {v['error']}" for k, v in metrics.items())
                }
            continue
        entry: dict[str, Any] = _aggregate_resume(ok)
        entry["by_source"] = metrics
        if on_step is not None:
            on_step("top10", resume, {"source": ",".join(source_names)})
        entry["top10"] = pick(resume, top, store)
        report["resumes"][resume] = entry

    if on_step is not None:
        on_step("done", None, report)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Headless-цикл поиска работы (демо)")
    ap.add_argument("--user", type=int, default=1)
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--resumes", default="",
                    help="Слоты резюме через запятую (по умолчанию все активные)")
    ap.add_argument("--top", type=int, default=0)
    ap.add_argument("--source", default="hh",
                    help="Источники через запятую (hh, habr, getmatch; по умолчанию hh)")
    ap.add_argument("--llm-provider", default="openai")
    ap.add_argument("--llm-base-url", default=None)
    ap.add_argument("--llm-api-key", default=None)
    ap.add_argument("--llm-model", default=None)
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=args.user, data_dir=args.data_dir, db_url=args.db_url)
    try:
        cfg = ws.config
        slots_arg = [r.strip() for r in args.resumes.split(",") if r.strip()]
        resumes = tuple(slots_arg) if slots_arg else None
        from core.sources import get_source

        source_names = [s.strip() for s in args.source.split(",") if s.strip()] or ["hh"]
        sources = [get_source(n, config=cfg) for n in source_names]

        llm = None
        if args.llm_api_key:
            from core.llm.client import LLMClient

            llm = LLMClient(
                provider=args.llm_provider,
                base_url=args.llm_base_url,
                api_key=args.llm_api_key,
                model=args.llm_model,
            )

        top = args.top if args.top > 0 else None
        report = run_cycle(ws, sources, llm, resumes, top)
        out = json.dumps(report, ensure_ascii=False, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(out)
        print(out)
        return 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
