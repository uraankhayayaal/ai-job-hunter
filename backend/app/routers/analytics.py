"""Privacy-аналитика: public-эндпоинт записи событий (без PII).

Self-hosted, cookieless: принимаем только event_type + path. Rate limit на IP.
Агрегация — по created_at (см. core.analytics.AnalyticsStore.counts).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.db import get_engine
from backend.app.errors import ApiError
from backend.app.ratelimit import rate_limit_analytics
from backend.app.schemas.data import AnalyticsEventRequest
from core.analytics import ALLOWED_EVENT_TYPES, AnalyticsError, AnalyticsStore

router = APIRouter(prefix="/analytics", tags=["analytics"])


def get_analytics_store() -> AnalyticsStore:
    return AnalyticsStore(get_engine())


@router.post(
    "/event",
    status_code=202,
    dependencies=[Depends(rate_limit_analytics)],
)
def record_event(
    body: AnalyticsEventRequest,
    store: AnalyticsStore = Depends(get_analytics_store),
) -> dict:
    """Записать privacy-событие. 422 при недопустимом event_type."""
    if body.event_type not in ALLOWED_EVENT_TYPES:
        raise ApiError("validation", f"недопустимый event_type: {body.event_type!r}", 422)
    try:
        event_id = store.record(body.event_type, body.path)
    except AnalyticsError as e:
        raise ApiError("validation", str(e), 422) from e
    return {"ok": True, "id": event_id}
