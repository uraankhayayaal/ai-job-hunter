"""Email-сервис (этап 5): отправка SMTP для алертов и восстановления пароля.

Юнит-тесты без БД: send_email с замещённым smtplib.
"""
from __future__ import annotations

import smtplib
from unittest.mock import MagicMock, patch

import pytest

from backend.app.config import Settings
from backend.app.email_service import EmailError, send_email


def _settings(**kw) -> Settings:
    base = dict(
        env="test",
        alerts_smtp_host="smtp.example.com",
        alerts_smtp_port=587,
        alerts_smtp_user="user@example.com",
        alerts_smtp_password="secret",
        alerts_smtp_from="JobHunter <no-reply@example.com>",
        alerts_smtp_to="ops@example.com",
    )
    base.update(kw)
    return Settings(**base)


def test_send_email_not_configured():
    settings = _settings(alerts_smtp_host="")
    with pytest.raises(EmailError):
        send_email(settings, "a@b.c", "subject", "body")


def test_send_email_starttls_login_and_send():
    settings = _settings()  # порт 587 -> STARTTLS
    smtp = MagicMock()
    with patch("smtplib.SMTP") as smtp_cls:
        smtp_cls.return_value.__enter__.return_value = smtp
        send_email(settings, "to@example.com", "Subject", "Body")
    smtp.starttls.assert_called_once_with()
    smtp.login.assert_called_once_with("user@example.com", "secret")
    smtp.send_message.assert_called_once()
    msg = smtp.send_message.call_args.args[0]
    assert msg["Subject"] == "Subject"
    assert msg["To"] == "to@example.com"
    assert msg["From"] == "JobHunter <no-reply@example.com>"
    assert msg.get_content().strip() == "Body"


def test_send_email_ssl_port_465():
    settings = _settings(alerts_smtp_port=465)
    smtp = MagicMock()
    with patch("smtplib.SMTP_SSL") as smtp_cls:
        smtp_cls.return_value.__enter__.return_value = smtp
        send_email(settings, "to@example.com", "Subject", "Body")
    smtp.starttls.assert_not_called()
    smtp.send_message.assert_called_once()


def test_send_email_smtp_failure_raises_email_error():
    settings = _settings()
    smtp = MagicMock()
    smtp.login.side_effect = smtplib.SMTPException("auth failed")
    with patch("smtplib.SMTP") as smtp_cls:
        smtp_cls.return_value.__enter__.return_value = smtp
        with pytest.raises(EmailError):
            send_email(settings, "to@example.com", "Subject", "Body")
