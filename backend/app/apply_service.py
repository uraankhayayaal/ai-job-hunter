"""Ядро отклика: guard -> source.apply (CDP) -> record (БД).

Явный API-вызов (этап 3, задача 3): отклик делается только через
POST /vacancies/{id}/apply; guard_check обязателен до отклика.
`source` — injectable (в тестах — фейковый источник без CDP).

Порядок (совпадает с legacy-флоу cdp_actions):
  1. guard_check.run_checks — блок => ничего не делаем (статус blocked);
  2. source.apply — CDP-отклик на hh.ru (капча/ошибка => без записи в БД);
  3. record_apply.record — фиксация в applications + vacancies (повторный guard).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from core.guard_check import run_checks
from core.models import DEFAULT_SOURCE
from core.record_apply import record
from core.sources.base import (
    CaptchaError,
    ReloginRequiredError,
    SourceError,
    SourceNotSupported,
)
from core.storage.base import Storage


def perform_apply(
    storage: Storage,
    source: Any,
    cfg: dict,
    vacancy_id: str,
    resume: str,
    letter: str = "",
    hypothesis: str = "",
    customization: str = "",
    source_name: str = DEFAULT_SOURCE,
    manual: bool = False,
) -> dict:
    """Ядро отклика. Возвращает результат (dict), не бросает исключений.

    status: applied | blocked | needs_captcha | needs_relogin | unsupported
    | not_found | error.

    `source_name` — источник вакансии (ключ (source, id)); поиск строки,
    гвард и фиксация учитывают источник.
    `manual` — ручной режим: source.apply не вызывается (отклик сделан
    пользователем на сайте), только guard + фиксация в БД.
    """
    vacancy_id = str(vacancy_id or "").strip()
    resume = (resume or "").strip()
    source_name = (source_name or DEFAULT_SOURCE).strip() or DEFAULT_SOURCE
    if not vacancy_id:
        msg = "vacancy_id is required"
        return {"status": "error", "error": msg, "errors": [msg]}
    if resume not in ("R1", "R2"):
        msg = f"resume must be R1 or R2 (got {resume!r})"
        return {"status": "error", "error": msg, "errors": [msg]}

    vac = storage.find_vacancy(vacancy_id, resume, source_name)
    if vac is None:
        msg = f"вакансия {vacancy_id} не найдена в слоте {resume}"
        return {"status": "not_found", "error": msg, "errors": [msg]}
    company = (vac.get("компания") or "").strip()
    title = (vac.get("вакансия") or "").strip()

    today = date.today()
    dstr = today.isoformat()

    # 1. гвард до отклика (исключённые компании, кулдаун, лимиты)
    guard = run_checks(vacancy_id, company, today, storage, cfg, source=source_name)
    if guard["status"] != "ok":
        return {"status": "blocked", "guard": guard, "errors": []}

    # 2. CDP-отклик (source — injectable); ручной режим — пропуск
    if not manual:
        try:
            result = source.apply(vacancy_id, resume, letter=letter)
        except SourceNotSupported as exc:
            return {"status": "unsupported", "error": str(exc), "errors": [str(exc)]}
        except CaptchaError as exc:
            return {
                "status": "needs_captcha",
                "stage": "captcha",
                "error": str(exc),
                "errors": [str(exc)],
            }
        except ReloginRequiredError as exc:
            # Сессия hh.ru истекла (до SourceError — подкласс): отклик не
            # выполняется, пользователю — повторный логин (уведомление в ЛК).
            return {
                "status": "needs_relogin",
                "stage": "relogin",
                "error": str(exc),
                "errors": [str(exc)],
            }
        except SourceError as exc:
            return {"status": "error", "error": str(exc), "errors": [str(exc)]}

        if result.get("captcha"):
            return {
                "status": "needs_captcha",
                "stage": result.get("stage"),
                "error": "капча на hh.ru",
                "errors": ["капча на hh.ru"],
            }
        if not result.get("ok"):
            err = result.get("error") or "отклик не выполнен"
            return {"status": "error", "error": err, "stage": result.get("stage"), "errors": [err]}

    # 3. фиксация в БД (повторный guard, upsert applications + vacancies)
    rec = record(vacancy_id, resume, company, title, hypothesis, customization,
                 dstr, storage, cfg, source=source_name)
    if rec["status"] != "ok":
        return {
            "status": "blocked",
            "guard": rec.get("guard"),
            "errors": rec.get("errors", []),
        }

    app_final = _find_application(storage, vacancy_id, resume, dstr, source_name)
    vac_final = storage.find_vacancy(vacancy_id, resume, source_name)
    return {"status": "applied", "application": app_final, "vacancy": vac_final, "errors": []}


def _find_application(
    storage: Storage, vacancy_id: str, resume: str, date_str: str,
    source_name: str = DEFAULT_SOURCE,
) -> dict | None:
    """Точная строка отклика (source, вакансия_id, резюме, дата)."""
    for r in storage.load_applications(resume):
        if (
            (r.get("source") or DEFAULT_SOURCE).strip() == source_name
            and (r.get("вакансия_id") or "").strip() == vacancy_id
            and (r.get("дата") or "").strip() == date_str
        ):
            return r
    return None
