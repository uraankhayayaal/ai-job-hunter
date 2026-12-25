"""REST API: дашборд — сводные метрики по вакансиям и откликам + статистика."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends

from backend.app.deps import get_user_storage
from core.models import DEFAULT_SOURCE
from core.stats import api_summary, compute, load_window_weeks
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# статусы откликов, считающиеся «положительным» исходом (приглашение+)
POSITIVE_APPLICATION_STATUSES = frozenset({"приглашение", "собеседование", "оффер"})


@router.get("")
def dashboard(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    vacs = storage.load_vacancies()
    apps = storage.load_applications()

    total_vacancies = len(vacs)
    researched = sum(1 for v in vacs if (v.get("исследовано") or "").strip())
    applied_vac = sum(1 for v in vacs if (v.get("отклик") or "").strip())
    top10 = sum(1 for v in vacs if (v.get("топ10") or "").strip() == "да")

    by_status: dict[str, int] = {}
    by_source_vac: dict[str, dict[str, int]] = {}
    for v in vacs:
        st = (v.get("статус") or "").strip() or "(пусто)"
        by_status[st] = by_status.get(st, 0) + 1
        src = (v.get("source") or DEFAULT_SOURCE).strip() or DEFAULT_SOURCE
        d = by_source_vac.setdefault(src, {"total": 0, "researched": 0, "applied": 0, "top10": 0})
        d["total"] += 1
        if (v.get("исследовано") or "").strip():
            d["researched"] += 1
        if (v.get("отклик") or "").strip():
            d["applied"] += 1
        if (v.get("топ10") or "").strip() == "да":
            d["top10"] += 1

    total_apps = len(apps)
    invitations = sum(
        1 for a in apps if (a.get("статус") or "").strip() in POSITIVE_APPLICATION_STATUSES
    )
    rejections = sum(1 for a in apps if (a.get("статус") or "").strip() == "отказ")
    conversion = round(invitations / total_apps, 4) if total_apps else 0.0

    by_source_app: dict[str, dict] = {}
    for a in apps:
        src = (a.get("source") or DEFAULT_SOURCE).strip() or DEFAULT_SOURCE
        d = by_source_app.setdefault(src, {"total": 0, "invitations": 0, "rejections": 0})
        d["total"] += 1
        st = (a.get("статус") or "").strip()
        if st in POSITIVE_APPLICATION_STATUSES:
            d["invitations"] += 1
        if st == "отказ":
            d["rejections"] += 1
    for stats in by_source_app.values():
        stats["conversion"] = round(stats["invitations"] / stats["total"], 4) if stats["total"] else 0.0

    return {
        "vacancies": {
            "total": total_vacancies,
            "researched": researched,
            "applied": applied_vac,
            "top10": top10,
            "by_status": by_status,
            "by_source": by_source_vac,
        },
        "applications": {
            "total": total_apps,
            "invitations": invitations,
            "rejections": rejections,
            "conversion": conversion,
            "by_source": by_source_app,
        },
    }


@router.get("/stats")
def dashboard_stats(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    """Статистика по неделям/дням (реюз core.stats.compute, детерминированно)."""
    ref = date.today()
    window_weeks = load_window_weeks(storage.ws.config)
    result = compute(
        storage.load_applications(), storage.load_vacancies(), ref, window_weeks
    )
    return api_summary(result, ref)
