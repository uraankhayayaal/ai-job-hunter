"""Точка входа FastAPI: /healthz, /readyz, CORS из env, роуты.

JSON-логи настраиваются при импорте модуля (см. logging_config.py): uvicorn
импортирует приложение в каждом процессе (обычном и reload-сабпроцессе) уже
после собственного configure_logging, поэтому наша конфигурация применяется
везде и перекрывает дефолт uvicorn.
Этап 1 — скелет. Этап 3 — auth + REST API + job runner (in-process).
Этап 9 инкремент 9 — runner_mode=celery: джобы исполняет Celery-воркер,
SSE-события — шина (app.state.events_bus, Redis pub/sub + фолбэк в опрос БД).
"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import get_settings
from backend.app.errors import register_error_handlers
from backend.app.events_bus import EventBus, build_events_bus
from backend.app.logging_config import configure_logging
from backend.app.routers import (
    analytics,
    applications,
    auth,
    billing,
    cycles,
    dashboard,
    hh,
    jobs,
    monitoring,
    profile,
    research,
    resumes,
    settings,
    vacancies,
)
from backend.app.runner import JobRunner

configure_logging(get_settings().log_level)


def create_app(
    runner: JobRunner | None = None,
    events_bus: EventBus | None = None,
) -> FastAPI:
    app_settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if runner is not None:
            app.state.runner = runner
        else:
            from backend.app.db import get_engine

            app.state.runner = JobRunner(get_engine())
        # Шина событий для SSE (этап 9, инкремент 9): celery-режим — Redis
        # pub/sub, иначе — NullBus (опрос БД). Инжектится в тестах.
        app.state.events_bus = (
            events_bus if events_bus is not None else build_events_bus(app_settings)
        )
        # AlertService (этап 4/9): персистентный кулдаун алертов между
        # запросами (RAM-алерт /monitoring/status, relogin hh.ru).
        from backend.app.alerting import AlertService
        from backend.app.db import get_engine as _get_engine
        from core.metrics import MetricsStore

        app.state.alerts = AlertService(
            app_settings, MetricsStore(_get_engine())
        )
        try:
            yield
        finally:
            app.state.runner.shutdown(wait=True)

    app = FastAPI(title="ai-job-hunter API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_error_handlers(app)
    app.include_router(auth.router)
    app.include_router(vacancies.router)
    app.include_router(applications.router)
    app.include_router(research.router)
    app.include_router(profile.router)
    app.include_router(resumes.router)
    app.include_router(cycles.router)
    app.include_router(dashboard.router)
    app.include_router(jobs.router)
    app.include_router(settings.router)
    app.include_router(billing.router)
    app.include_router(hh.router)
    app.include_router(analytics.router)
    app.include_router(monitoring.router)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict:
        from backend.app.db import check_database

        db_ok = check_database()
        return {"status": "ok" if db_ok else "degraded", "database": db_ok}

    return app


app = create_app()
