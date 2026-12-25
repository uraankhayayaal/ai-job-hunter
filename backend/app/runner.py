"""Исполнение джобов: in-process раннер (ThreadPoolExecutor) и Celery-воркер.

process-режим (дефолт): один воркер (max_workers=1) — джобы сериализуются,
конфликты данных исключены. Состояние — в Postgres (jobs/job_events), SSE
читает job_events. Цикл выполняется в отдельном потоке через injectable
cycle_fn (testability).

celery-режим (этап 9, инкремент 9): джобы исполняет Celery-воркер
(backend/app/tasks.py, очередь Redis); состояние разделяется через Postgres
(атомарные переходы JobStore = дедупликация между процессами), nudge для SSE
— через Redis pub/sub (events_bus.py). Общая логика исполнения — execute_job.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.engine import Engine

from backend.app.alerting import AlertService
from backend.app.events_bus import EventBus
from core.cycle import OnStep, run_cycle
from core.jobs import JobError, JobStore
from core.metrics import (
    EVENT_CAPTCHA,
    EVENT_JOB_DONE,
    EVENT_JOB_FAILED,
    EVENT_RELOGIN,
    EVENT_SOURCE_ERROR,
    MetricsStore,
    source_from_error,
)
from core.sources.base import CaptchaError, ReloginRequiredError, SourceError
from core.sql_schema import jobs

logger = logging.getLogger(__name__)

CycleFn = Callable[[int, dict, Engine, OnStep], Any]
RunnerMode = Literal["process", "celery"]


def default_cycle_fn(user_id: int, params: dict, engine: Engine, on_step: OnStep) -> dict:
    """Реальный цикл: Workspace + SqlStorage (shared engine) + HHSource + LLM (BYO/платформа).

    LLM: приоритет BYO-ключ пользователя (user_llm, Fernet) > дефолтная модель
    платформы (ключ из env, токены с баланса). Без доступной модели или при
    превышении дневного лимита — детерминированный режим (llm=None). После цикла
    токены записываются в llm_usage; при использовании модели платформы —
    списываются с баланса (token_balance).

    Подключение hh.ru (промежуточный вариант): resumes (hash на слот) и cdp_url
    берутся из hh_gateway (общий CDP-браузер, единый контекст); per-user
    контекст — этап 4 (контракт не меняется).
    """
    from backend.app.config import get_settings
    from backend.app.hh_gateway import build_sources
    from backend.app.llm_gateway import (
        build_llm_client,
        deduct_balance,
        record_cycle_usage,
    )
    from core.storage.sql import SqlStorage
    from core.workspace import Workspace

    settings = get_settings()
    ws = Workspace(user_id=user_id, db_url=settings.database_url)
    try:
        storage = SqlStorage(ws, engine=engine)
        # активные источники пользователя (hh + habr + getmatch) — из hh_gateway (шов для этапа 4)
        sources = build_sources(storage, settings, config=ws.config)
        sel = build_llm_client(storage, settings)
        llm = sel.client
        if llm is None:
            logger.info(
                "пользователь %s: LLM отключён (%s) — детерминированный режим",
                user_id, sel.reason,
            )
        resumes = params.get("resumes")
        top = params.get("top")
        report = run_cycle(
            ws,
            sources,
            llm,
            resumes=tuple(resumes) if resumes else None,
            top=top,
            storage=storage,
            on_step=on_step,
        )
        if llm is not None:
            record_cycle_usage(storage, llm)
            if sel.source == "platform":
                deduct_balance(storage, llm)
        return report
    finally:
        ws.close()


def execute_job(
    engine: Engine,
    job_id: int,
    *,
    cycle_fn: CycleFn | None = None,
    metrics: MetricsStore | None = None,
    alerts: AlertService | None = None,
    bus: EventBus | None = None,
) -> None:
    """Выполнить джоб: общая логика in-process раннера и Celery-воркера.

    Переходы состояния атомарны (JobStore): второй исполнитель не подхватит
    тот же джоб (конфликт pending→running → JobError, пропуск). После каждого
    события в БД — nudge в шину (bus); сбой шины не ломает джоб — событие в
    БД, SSE подхватит его опросом.
    """
    cycle_fn = cycle_fn or default_cycle_fn
    if metrics is None:
        metrics = MetricsStore(engine)
    if alerts is None:
        from backend.app.config import get_settings

        alerts = AlertService(get_settings(), metrics)

    def _nudge() -> None:
        if bus is None:
            return
        try:
            bus.publish(job_id)
        except Exception:  # noqa: BLE001 — шина не критична для джоба
            logger.warning(
                "джоб %s: не удалось опубликовать nudge события",
                job_id, exc_info=True,
            )

    def _record(
        event_type: str,
        *,
        source: str | None = None,
        user_id: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Событие метрик + проверка алерта. Сбой не ломает выполнение джоба."""
        try:
            metrics.record(
                event_type, source=source, user_id=user_id, detail=detail
            )
        except Exception:  # noqa: BLE001 — метрики не критичны для джоба
            logger.exception("не удалось записать событие метрик %s", event_type)
            return
        try:
            alerts.maybe_alert(event_type, source)
        except Exception:  # noqa: BLE001 — сбой алерта не роняет джоб
            logger.exception("сбой проверки алерта для %s", event_type)

    def _fail(store: JobStore, error: str) -> None:
        job = store.get_job(job_id)
        attempt = int(job["attempt"]) if job else 1
        max_attempts = int(job["max_attempts"]) if job else 3
        store.finish(
            job_id,
            "failed",
            error=error,
            event_data={"attempt": attempt, "final": attempt >= max_attempts},
        )
        _nudge()

    store: JobStore | None = None
    user_id: int | None = None
    try:
        with engine.connect() as conn:
            row = conn.execute(
                select(jobs).where(jobs.c.id == job_id)
            ).mappings().first()
        if row is None:
            logger.warning("джоб %s не найден, пропуск", job_id)
            return
        user_id = int(row["user_id"])
        params = row["params"] or {}
        store = JobStore(engine, user_id)
        store.transition(job_id, "running")
        store.emit_event(job_id, "started")
        _nudge()

        def on_step(step: str, resume: str | None, payload: dict) -> None:
            store.emit_event(job_id, step, {"resume": resume, **payload})
            _nudge()
            if resume is not None:
                store.set_current_step(job_id, f"{resume}:{step}")
            if step == "error":
                # ошибка источника в цикле: источник уже в payload
                _record(
                    EVENT_SOURCE_ERROR,
                    source=payload.get("source"),
                    user_id=user_id,
                    detail={"error": payload.get("error"), "resume": resume},
                )

        report = cycle_fn(user_id, params, engine, on_step)
        store.finish(job_id, "done", result=report)
        _nudge()
        _record(EVENT_JOB_DONE, user_id=user_id)
    except CaptchaError as exc:
        logger.warning("джоб %s: капча: %s", job_id, exc)
        _record(
            EVENT_CAPTCHA,
            source=source_from_error(str(exc)),
            user_id=user_id,
            detail={"error": str(exc)},
        )
        if store is not None:
            store.finish(job_id, "needs_captcha", error=str(exc))
            _nudge()
    except ReloginRequiredError as exc:
        # Сессия hh.ru истекла (до SourceError — подкласс): событие + алерт,
        # джоб — failed (цикл мутаций не выполняет, фолбэк — повторный логин).
        logger.warning("джоб %s: сессия hh.ru истекла: %s", job_id, exc)
        _record(
            EVENT_RELOGIN,
            source=source_from_error(str(exc)),
            user_id=user_id,
            detail={"error": str(exc)},
        )
        if store is not None:
            _fail(store, str(exc))
    except SourceError as exc:
        logger.error("джоб %s: ошибка источника: %s", job_id, exc)
        _record(
            EVENT_SOURCE_ERROR,
            source=source_from_error(str(exc)),
            user_id=user_id,
            detail={"error": str(exc)},
        )
        if store is not None:
            _fail(store, str(exc))
    except JobError as exc:
        # конфликт перехода (джоб удалён/уже переведён) — не критично
        logger.warning("джоб %s: конфликт состояния: %s", job_id, exc)
    except Exception as exc:  # noqa: BLE001 — не убиваем поток
        logger.exception("джоб %s: неожиданная ошибка", job_id)
        _record(
            EVENT_JOB_FAILED,
            user_id=user_id,
            detail={"error": str(exc)},
        )
        if store is not None:
            _fail(store, f"непредвиденная ошибка: {exc}")


class JobRunner:
    """Запуск джобов в пуле потоков (process-режим); состояние — в JobStore.

    celery-режим: submit диспетчирует джоб в воркер (run_job.delay), пул
    потоков не используется; дедупликация повторных submit — атомарный
    переход pending→running в JobStore (второй воркер джоб не подхватит).
    """

    def __init__(
        self,
        engine: Engine,
        *,
        max_workers: int = 1,
        cycle_fn: CycleFn | None = None,
        metrics: MetricsStore | None = None,
        alerts: AlertService | None = None,
        mode: RunnerMode | None = None,
    ):
        self.engine = engine
        self._cycle_fn = cycle_fn or default_cycle_fn
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self._lock = threading.Lock()
        self._inflight: set[int] = set()
        # Мониторинг (этап 9, секция 3): события в system_events + алерты.
        # По умолчанию — из engine и настроек; инжектятся в тестах.
        self._metrics = metrics or MetricsStore(engine)
        if alerts is None:
            from backend.app.config import get_settings

            alerts = AlertService(get_settings(), self._metrics)
        self._alerts = alerts
        # Режим исполнения (этап 9, инкремент 9): process (дефолт) / celery.
        from backend.app.config import get_settings

        self._mode: RunnerMode = mode if mode is not None else get_settings().runner_mode

    # ------------------------------------------------------------- управление
    def submit(self, job_id: int) -> None:
        """Поставить джоб в очередь (игнорировать, если уже в работе)."""
        if self._mode == "celery":
            from backend.app.tasks import run_job

            run_job.delay(job_id)
            return
        with self._lock:
            if job_id in self._inflight:
                return
            self._inflight.add(job_id)
        self._executor.submit(self._run, job_id)

    def shutdown(self, wait: bool = True) -> None:
        if self._mode == "celery":
            return
        self._executor.shutdown(wait=wait)

    # ------------------------------------------------------------- выполнение
    def _run(self, job_id: int) -> None:
        try:
            execute_job(
                self.engine,
                job_id,
                cycle_fn=self._cycle_fn,
                metrics=self._metrics,
                alerts=self._alerts,
            )
        finally:
            with self._lock:
                self._inflight.discard(job_id)
