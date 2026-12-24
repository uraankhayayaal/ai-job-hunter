"""Точка входа FastAPI: /healthz, /readyz, CORS из env.

JSON-логи настраиваются при импорте модуля (см. logging_config.py): uvicorn
импортирует приложение в каждом процессе (обычном и reload-сабпроцессе) уже
после собственного configure_logging, поэтому наша конфигурация применяется
везде и перекрывает дефолт uvicorn.
Этап 1 — скелет. Этапы 2–3 добавляют роуты (auth, данные, job runner).
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import get_settings
from backend.app.logging_config import configure_logging

configure_logging(get_settings().log_level)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ai-job-hunter API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
