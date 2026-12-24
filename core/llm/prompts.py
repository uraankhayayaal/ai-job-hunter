"""Промпты и контракты LLM-задач (шаг 2 цикла).

Контракты вывода зафиксированы в AGENTS.md / skills:
  - классификация: JSON-массив [{id, req_common, req_key, req_niche,
    relevance, important, fit_score}] (fit_score 1..10);
  - cover letter / критика / сводка — текст.

Функции возвращают список сообщений OpenAI-формата [{role, content}].
"""
from __future__ import annotations

import json

CLASSIFY_SYSTEM = """Ты — аналитик рынка труда. Проанализируй вакансии и оцени их
релевантность для кандидата по заданному резюме-профилю.

Для КАЖДОЙ вакансии выдай JSON-объект с полями:
- id: идентификатор вакансии (точно как во входных данных);
- req_common: базовые требования для роли (общие, фразы через «;»);
- req_key: ядро вакансии — ключевые требования (фразы через «;»);
- req_niche: редкие/специфичные требования (фразы через «;»);
- relevance: одна из «высокая», «средняя», «низкая»;
- important: что важно в вакансии (кратко, 1-2 предложения);
- fit_score: целое число 1..10 — соответствие кандидата вакансии (10 = идеальное).

Верни ТОЛЬКО JSON-массив объектов, без пояснений и markdown."""

COVER_LETTER_SYSTEM = """Ты — карьерный консультант. Напиши короткое сопроводительное
письмо (не более {max_chars} символов) на вакансию от имени кандидата.
Акцентируй релевантный опыт и навыки под требования вакансии. Без формальных
приветствий («Уважаемые...») и подписи. Только текст письма."""

CRITIQUE_SYSTEM = """Ты — критик резюме hh.ru. Проанализируй резюме относительно
требований найденных вакансий. Выяви разрывы по навыкам/ключевым словам и предложи
конкретные правки (что добавить/убрать/переформулировать) с гипотезой влияния на
метрики (просмотры, приглашения). Структурируй ответ: разрывы, правки, гипотезы."""

SUMMARY_SYSTEM = """Ты — аналитик рынка труда. Сведи требования из списка ваканций в
краткую сводку для кандидата: (1) частые требования, (2) новые/редкие требования,
(3) разрывы относительно профиля кандидата. Отвечай кратко, списком."""


def _compact_detail(d: dict) -> dict:
    """Компактный вид детали для промпта (только содержательные поля)."""
    return {k: d.get(k, "") for k in
            ("id", "company", "title", "salary", "req", "resp", "offer", "skills")
            if d.get(k)}


def classify_messages(details: list[dict], resume_context: str, resume_slot: str) -> list[dict[str, str]]:
    """Сообщения для классификации деталей в 3 слоя + fit_score."""
    user = (
        f"Профиль кандидата (резюме {resume_slot}):\n{resume_context}\n\n"
        "Вакансии:\n" + json.dumps([_compact_detail(d) for d in details],
                                   ensure_ascii=False, indent=2)
    )
    return [{"role": "system", "content": CLASSIFY_SYSTEM},
            {"role": "user", "content": user}]


def cover_letter_messages(vacancy: dict, resume_context: str, max_chars: int) -> list[dict[str, str]]:
    system = COVER_LETTER_SYSTEM.format(max_chars=max_chars)
    user = (
        f"Профиль кандидата:\n{resume_context}\n\n"
        "Вакансия:\n" + json.dumps(_compact_detail(vacancy), ensure_ascii=False, indent=2)
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def critique_messages(resume_text: str, requirements: list[str]) -> list[dict[str, str]]:
    user = (
        f"Резюме:\n{resume_text}\n\n"
        "Требования вакансий:\n" + "\n".join(f"- {r}" for r in requirements)
    )
    return [{"role": "system", "content": CRITIQUE_SYSTEM},
            {"role": "user", "content": user}]


def summary_messages(details: list[dict], resume_context: str) -> list[dict[str, str]]:
    user = (
        f"Профиль кандидата:\n{resume_context}\n\n"
        "Вакансии:\n" + json.dumps([_compact_detail(d) for d in details],
                                   ensure_ascii=False, indent=2)
    )
    return [{"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": user}]
