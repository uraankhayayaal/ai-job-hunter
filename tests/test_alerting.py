"""Алерты мониторинга (этап 9, секция 3): backend.app.alerting.AlertService.

Пороги + кулдаун + инжектируемые каналы. Тесты детерминированы: фейковый
sender и управляемое время (now_fn). Требуют Postgres (MetricsStore).
Таблица system_events чистится перед каждым тестом для изоляции счётчиков.
"""
from __future__ import annotations

import os
import types

import pytest
from sqlalchemy import create_engine, text

from backend.app.alerting import AlertService, build_senders
from backend.app.config import Settings
from core.metrics import (
    EVENT_CAPTCHA,
    EVENT_JOB_DONE,
    EVENT_RAM_PRESSURE,
    EVENT_RELOGIN,
    EVENT_SOURCE_ERROR,
    MetricsStore,
)
from core.sql_schema import core_metadata


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


def _settings(**kw) -> Settings:
    base = dict(
        env="test",
        alerts_enabled=True,
        alert_window_minutes=60,
        alert_cooldown_minutes=30,
        alert_captcha_threshold=2,
        alert_source_error_threshold=3,
    )
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def engine():
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    eng = create_engine(url, future=True)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        eng.dispose()
        pytest.skip(f"Postgres недоступен: {e}")
    core_metadata.create_all(eng)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM system_events"))
    yield eng
    eng.dispose()


class _Clock:
    """Управляемое время для детерминированного кулдауна."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def fn(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _service(engine, *, senders, clock, **settings_kw):
    settings = _settings(**settings_kw)
    metrics = MetricsStore(engine)
    svc = AlertService(settings, metrics, senders=senders, now_fn=clock.fn)
    return svc, metrics


# ------------------------------------------------------------------ логика алертов
def test_disabled_no_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock, alerts_enabled=False)
    metrics.record(EVENT_CAPTCHA, source="hh")
    metrics.record(EVENT_CAPTCHA, source="hh")
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is False
    assert sent == []


def test_below_threshold_no_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_CAPTCHA, source="hh")  # 1 < 2
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is False
    assert sent == []


def test_threshold_triggers_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_CAPTCHA, source="hh")
    metrics.record(EVENT_CAPTCHA, source="hh")  # 2 >= 2
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is True
    assert len(sent) == 1
    assert "капч" in sent[0]
    assert "hh" in sent[0]


def test_cooldown_suppresses_repeat(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_CAPTCHA, source="hh")
    metrics.record(EVENT_CAPTCHA, source="hh")
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is True
    # в пределах кулдауна (30 мин) — повтор не шлится
    clock.advance(60)  # 1 мин
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is False
    assert len(sent) == 1
    # после кулдауна — шлится снова
    clock.advance(30 * 60)  # ещё 30 мин
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is True
    assert len(sent) == 2


def test_source_error_threshold(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_SOURCE_ERROR, source="habr")
    metrics.record(EVENT_SOURCE_ERROR, source="habr")  # 2 < 3
    assert svc.maybe_alert(EVENT_SOURCE_ERROR, "habr") is False
    metrics.record(EVENT_SOURCE_ERROR, source="habr")  # 3 >= 3
    assert svc.maybe_alert(EVENT_SOURCE_ERROR, "habr") is True
    assert "ошибок источника" in sent[0]


def test_no_threshold_event_type(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_JOB_DONE, source="hh")
    assert svc.maybe_alert(EVENT_JOB_DONE, "hh") is False
    assert sent == []


def test_sender_failure_does_not_raise(engine):
    def bad_sender(text: str) -> None:
        raise RuntimeError("канал упал")

    clock = _Clock()
    sent: list[str] = []
    svc, metrics = _service(engine, senders=[bad_sender, sent.append], clock=clock)
    metrics.record(EVENT_CAPTCHA, source="hh")
    metrics.record(EVENT_CAPTCHA, source="hh")
    # сбой первого канала не роняет второй
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is True
    assert len(sent) == 1


def test_alert_records_alert_sent_event(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock)
    metrics.record(EVENT_CAPTCHA, source="hh")
    metrics.record(EVENT_CAPTCHA, source="hh")
    assert svc.maybe_alert(EVENT_CAPTCHA, "hh") is True
    # отправленный алерт фиксируется событием alert_sent
    assert metrics.count_in_window("alert_sent", "hh", window_minutes=60) == 1


# ------------------------------------------------------------------ RAM-алерты (этап 4/9)
def test_ram_below_threshold_no_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, _ = _service(engine, senders=[sent.append], clock=clock, alert_ram_percent=85)
    assert svc.maybe_alert_ram(50.0) is False
    assert sent == []


def test_ram_above_threshold_triggers_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock, alert_ram_percent=85)
    assert svc.maybe_alert_ram(90.0) is True
    assert len(sent) == 1
    assert "RAM" in sent[0]
    # событие пишется только при фактической отправке
    assert metrics.count_in_window(EVENT_RAM_PRESSURE, None, window_minutes=60) == 1


def test_ram_disabled_when_zero(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, _ = _service(engine, senders=[sent.append], clock=clock, alert_ram_percent=0)
    assert svc.maybe_alert_ram(99.0) is False
    assert sent == []


def test_ram_cooldown_suppresses_repeat(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, _ = _service(engine, senders=[sent.append], clock=clock, alert_ram_percent=85)
    assert svc.maybe_alert_ram(90.0) is True
    clock.advance(60)  # 1 мин < кулдаун 30 мин
    assert svc.maybe_alert_ram(95.0) is False
    assert len(sent) == 1
    clock.advance(30 * 60)
    assert svc.maybe_alert_ram(95.0) is True
    assert len(sent) == 2


# ------------------------------------------------------------------ relogin-алерты (этап 4)
def test_relogin_threshold_triggers_alert(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock, alert_relogin_threshold=1)
    metrics.record(EVENT_RELOGIN, source="hh")
    assert svc.maybe_alert(EVENT_RELOGIN, "hh") is True
    assert "логин" in sent[0]
    assert "hh" in sent[0]


def test_relogin_cooldown_suppresses_repeat(engine):
    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock, alert_relogin_threshold=1)
    metrics.record(EVENT_RELOGIN, source="hh")
    assert svc.maybe_alert(EVENT_RELOGIN, "hh") is True
    clock.advance(60)  # в пределах кулдауна — повтор не шлится
    assert svc.maybe_alert(EVENT_RELOGIN, "hh") is False
    assert len(sent) == 1


# ------------------------------------------------------------------ notify_relogin (хелпер)
def _fake_request(alerts) -> types.SimpleNamespace:
    """Фейковый Request: notify_relogin читает request.app.state.alerts."""
    return types.SimpleNamespace(
        app=types.SimpleNamespace(state=types.SimpleNamespace(alerts=alerts))
    )


def test_notify_relogin_records_event_and_alerts(engine, monkeypatch):
    from backend.app.alerting import notify_relogin

    sent: list[str] = []
    clock = _Clock()
    svc, metrics = _service(engine, senders=[sent.append], clock=clock, alert_relogin_threshold=1)
    monkeypatch.setattr("backend.app.db.get_engine", lambda: engine)
    notify_relogin(_fake_request(svc), "hh")
    # событие записано в MetricsStore
    assert metrics.count_in_window(EVENT_RELOGIN, "hh", window_minutes=60) == 1
    # алерт отправлен (порог 1)
    assert len(sent) == 1
    assert "логин" in sent[0]
    assert "hh" in sent[0]


def test_notify_relogin_no_alerts_state_still_records(engine, monkeypatch):
    from backend.app.alerting import notify_relogin

    monkeypatch.setattr("backend.app.db.get_engine", lambda: engine)
    # app.state без alerts — событие пишется, алерт не шлится, исключений нет
    request = types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace()))
    notify_relogin(request, "hh")
    assert MetricsStore(engine).count_in_window(EVENT_RELOGIN, "hh", window_minutes=60) == 1


# ------------------------------------------------------------------ build_senders
def test_build_senders_empty():
    settings = _settings(
        alerts_telegram_bot_token="",
        alerts_telegram_chat_id="",
        alerts_smtp_host="",
        alerts_smtp_to="",
    )
    assert build_senders(settings) == []


def test_build_senders_telegram():
    settings = _settings(
        alerts_telegram_bot_token="123:abc",
        alerts_telegram_chat_id="42",
        alerts_smtp_host="",
        alerts_smtp_to="",
    )
    assert len(build_senders(settings)) == 1


def test_build_senders_email():
    settings = _settings(
        alerts_telegram_bot_token="",
        alerts_telegram_chat_id="",
        alerts_smtp_host="smtp.example.com",
        alerts_smtp_to="a@b.c",
    )
    assert len(build_senders(settings)) == 1


def test_build_senders_both():
    settings = _settings(
        alerts_telegram_bot_token="123:abc",
        alerts_telegram_chat_id="42",
        alerts_smtp_host="smtp.example.com",
        alerts_smtp_to="a@b.c",
    )
    assert len(build_senders(settings)) == 2
