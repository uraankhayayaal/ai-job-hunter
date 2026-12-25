"""Алерты мониторинга (этап 9, секция 3): пороги + кулдаун, каналы telegram/email.

AlertService проверяет превышение порога событий (captcha / source_error) за
окно и отправляет алерт; при неистёкшем кулдауне — пропускает. Каналы —
инжектируемые senders (callable(text) -> None); по умолчанию строятся из
настроек (Telegram-бот, SMTP). Кулдаун — in-memory (сбрасывается при
перезапуске API). Сбой отправки не влияет на сбор метрик.
"""
from __future__ import annotations

import logging
import smtplib
import time
from collections.abc import Callable
from email.message import EmailMessage
from typing import Any

import httpx

from backend.app.config import Settings
from core.metrics import (
    EVENT_CAPTCHA,
    EVENT_RAM_PRESSURE,
    EVENT_RELOGIN,
    EVENT_SOURCE_ERROR,
    MetricsStore,
)

logger = logging.getLogger(__name__)

Sender = Callable[[str], None]


class AlertService:
    """Пороговые алерты с кулдауном (in-memory) и инжектируемыми каналами."""

    def __init__(
        self,
        settings: Settings,
        metrics: MetricsStore,
        *,
        senders: list[Sender] | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._metrics = metrics
        self._senders = senders if senders is not None else build_senders(settings)
        self._now = now_fn or time.time
        self._last_alert: dict[str, float] = {}

    def maybe_alert(self, event_type: str, source: str | None = None) -> bool:
        """Отправить алерт при превышении порога (с кулдауном). True — отправлен."""
        if not self._settings.alerts_enabled:
            return False
        threshold = self._threshold_for(event_type)
        if threshold is None:
            return False
        count = self._metrics.count_in_window(
            event_type, source, self._settings.alert_window_minutes
        )
        if count < threshold:
            return False
        key = f"{event_type}:{source or '-'}"
        now = self._now()
        last = self._last_alert.get(key, 0.0)
        if now - last < self._settings.alert_cooldown_minutes * 60:
            return False
        self._last_alert[key] = now
        self._dispatch(self._format(event_type, source, count))
        try:
            self._metrics.record(
                "alert_sent",
                source=source,
                detail={"event_type": event_type, "count": count},
            )
        except Exception:  # noqa: BLE001 — запись алерта не критична
            logger.exception("не удалось записать событие alert_sent")
        return True

    def maybe_alert_ram(self, usage_percent: float) -> bool:
        """Алерт по RAM (gauge, не счётчик событий; этап 4/9).

        Срабатывает, когда занятая память превышает порог
        (alert_ram_percent, 0 = выключено). Кулдаун общий (ключ
        ram_pressure) — повторный алерт не чаще alert_cooldown_minutes.
        Событие ram_pressure пишется только при фактической отправке
        (без спама system_events при каждом опросе /monitoring/status).
        """
        if not self._settings.alerts_enabled:
            return False
        threshold = self._settings.alert_ram_percent
        if threshold <= 0 or usage_percent < threshold:
            return False
        key = f"{EVENT_RAM_PRESSURE}:-"
        now = self._now()
        last = self._last_alert.get(key, 0.0)
        if now - last < self._settings.alert_cooldown_minutes * 60:
            return False
        self._last_alert[key] = now
        self._dispatch(
            f"[JobHunter] RAM: занято {usage_percent:.0f}% памяти "
            f"(порог {threshold}%) — пул браузеров под давлением"
        )
        try:
            self._metrics.record(
                EVENT_RAM_PRESSURE,
                source=None,
                detail={"usage_percent": usage_percent, "threshold": threshold},
            )
        except Exception:  # noqa: BLE001 — запись события не критична
            logger.exception("не удалось записать событие ram_pressure")
        return True

    def _threshold_for(self, event_type: str) -> int | None:
        if event_type == EVENT_CAPTCHA:
            return self._settings.alert_captcha_threshold
        if event_type == EVENT_SOURCE_ERROR:
            return self._settings.alert_source_error_threshold
        if event_type == EVENT_RELOGIN:
            return self._settings.alert_relogin_threshold
        return None

    def _format(self, event_type: str, source: str | None, count: int) -> str:
        src = source or "источник не определён"
        window = self._settings.alert_window_minutes
        if event_type == EVENT_CAPTCHA:
            desc = f"капч: {count} за {window} мин"
        elif event_type == EVENT_SOURCE_ERROR:
            desc = f"ошибок источника: {count} за {window} мин"
        elif event_type == EVENT_RELOGIN:
            desc = (
                f"сессия hh.ru истекла, требуется повторный логин: "
                f"{count} за {window} мин"
            )
        else:
            desc = f"событий «{event_type}»: {count} за {window} мин"
        return f"[JobHunter] {src}: {desc}"

    def _dispatch(self, text: str) -> None:
        for sender in self._senders:
            try:
                sender(text)
            except Exception:  # noqa: BLE001 — сбой канала не роняет остальные
                logger.exception("сбой отправки алерта")


def notify_relogin(request: Any, source_name: str) -> None:
    """Событие relogin_required + алерт (сессия hh.ru истекла, этап 4).

    Вызывается роутерами при ReloginRequiredError из мутаций (apply/boost).
    Запись события и алерт — best-effort: сбой не ломает ответ API.
    AlertService берётся из app.state (персистентный кулдаун).
    """
    try:
        from backend.app.db import get_engine
        from core.metrics import MetricsStore

        MetricsStore(get_engine()).record(
            EVENT_RELOGIN, source=source_name, detail={"reason": "session_expired"}
        )
    except Exception:  # noqa: BLE001 — запись события не критична
        logger.exception("не удалось записать событие relogin_required")
    alerts = getattr(request.app.state, "alerts", None)
    if alerts is not None:
        try:
            alerts.maybe_alert(EVENT_RELOGIN, source=source_name)
        except Exception:  # noqa: BLE001 — алерт не критичен
            logger.exception("не удалось отправить алерт relogin_required")


def build_senders(settings: Settings) -> list[Sender]:
    """Каналы по настройкам: Telegram-бот и/или email (SMTP)."""
    senders: list[Sender] = []
    if settings.alerts_telegram_bot_token and settings.alerts_telegram_chat_id:
        senders.append(_telegram_sender(settings))
    if settings.alerts_smtp_host and settings.alerts_smtp_to:
        senders.append(_email_sender(settings))
    return senders


def _telegram_sender(settings: Settings) -> Sender:
    url = f"https://api.telegram.org/bot{settings.alerts_telegram_bot_token}/sendMessage"

    def send(text: str) -> None:
        resp = httpx.post(
            url,
            json={"chat_id": settings.alerts_telegram_chat_id, "text": text},
            timeout=10.0,
        )
        resp.raise_for_status()

    return send


def _email_sender(settings: Settings) -> Sender:
    def send(text: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = "JobHunter: алерт мониторинга"
        msg["From"] = settings.alerts_smtp_from or settings.alerts_smtp_user
        msg["To"] = settings.alerts_smtp_to
        msg.set_content(text)
        if settings.alerts_smtp_port == 465:
            with smtplib.SMTP_SSL(
                settings.alerts_smtp_host, settings.alerts_smtp_port, timeout=10
            ) as smtp:
                _smtp_send(smtp, settings, msg)
        else:
            with smtplib.SMTP(
                settings.alerts_smtp_host, settings.alerts_smtp_port, timeout=10
            ) as smtp:
                smtp.starttls()
                _smtp_send(smtp, settings, msg)

    return send


def _smtp_send(smtp: smtplib.SMTP, settings: Settings, msg: EmailMessage) -> None:
    if settings.alerts_smtp_user:
        smtp.login(settings.alerts_smtp_user, settings.alerts_smtp_password)
    smtp.send_message(msg)


__all__ = ["AlertService", "Sender", "build_senders", "notify_relogin"]
