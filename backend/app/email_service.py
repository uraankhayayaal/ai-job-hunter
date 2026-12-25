"""Отправка email (SMTP): общий для алертов мониторинга и восстановления пароля.

Переиспользует настройки ALERTS_SMTP_* (host/port/user/password/from).
Получатель передаётся аргументом: алерты — alerts_smtp_to, восстановление
пароля — email пользователя. Порт 465 = SMTP_SSL, иначе STARTTLS.
"""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from backend.app.config import Settings

logger = logging.getLogger(__name__)


class EmailError(Exception):
    """Сбой отправки SMTP."""


def send_email(settings: Settings, to: str, subject: str, body: str) -> None:
    """Отправить текстовое письмо по SMTP; при сбое — EmailError."""
    if not settings.alerts_smtp_host:
        raise EmailError("SMTP не настроен (ALERTS_SMTP_HOST пуст)")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.alerts_smtp_from or settings.alerts_smtp_user
    msg["To"] = to
    msg.set_content(body)
    try:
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
    except smtplib.SMTPException as e:
        raise EmailError(f"сбой отправки SMTP: {e}") from e


def _smtp_send(smtp: smtplib.SMTP, settings: Settings, msg: EmailMessage) -> None:
    if settings.alerts_smtp_user:
        smtp.login(settings.alerts_smtp_user, settings.alerts_smtp_password)
    smtp.send_message(msg)


__all__ = ["EmailError", "send_email"]
