"""REST API: дашборд — сводные метрики по вакансиям и откликам."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.deps import get_user_storage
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
    for v in vacs:
        st = (v.get("статус") or "").strip() or "(пусто)"
        by_status[st] = by_status.get(st, 0) + 1

    total_apps = len(apps)
    invitations = sum(
        1 for a in apps if (a.get("статус") or "").strip() in POSITIVE_APPLICATION_STATUSES
    )
    rejections = sum(1 for a in apps if (a.get("статус") or "").strip() == "отказ")
    conversion = round(invitations / total_apps, 4) if total_apps else 0.0

    return {
        "vacancies": {
            "total": total_vacancies,
            "researched": researched,
            "applied": applied_vac,
            "top10": top10,
            "by_status": by_status,
        },
        "applications": {
            "total": total_apps,
            "invitations": invitations,
            "rejections": rejections,
            "conversion": conversion,
        },
    }
