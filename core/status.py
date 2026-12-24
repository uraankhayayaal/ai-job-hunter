"""Статусы вакансий/откликов и переходы «только вперёд» (единый источник).

Чистые функции и константы — без доступа к данным. Используется storage
(оба бэкенда), sync_negotiations, record_apply и т.д.
"""
from __future__ import annotations

# Допустимые значения статусов (единый словарь для всех модулей)
VACANCY_STATUSES: list[str] = [
    "не просмотрена", "проанализирована", "рассматриваю",
    "отклик", "ответ", "собеседование", "оффер",
    "отказ", "закрыта", "отсеяна_авто",
]
APPLICATION_STATUSES: list[str] = [
    "отправлен", "просмотрен", "приглашение", "собеседование",
    "оффер", "отказ",
]
RELEVANCE_VALUES: list[str] = ["высокая", "средняя", "низкая", "не оценена"]

# Ранги статусов (единый источник для переходов «только вперёд»)
VACANCY_STATUS_RANK: dict[str, int] = {
    "не просмотрена": 0, "проанализирована": 1, "рассматриваю": 2,
    "отклик": 3, "ответ": 4, "собеседование": 5,
    "оффер": 6, "отказ": 6, "закрыта": 7, "отсеяна_авто": 7,
}
APPLICATION_STATUS_RANK: dict[str, int] = {
    "отправлен": 0, "просмотрен": 1, "приглашение": 2,
    "собеседование": 3, "оффер": 4, "отказ": 4,
}
TERMINAL_VACANCY_STATUSES: frozenset[str] = frozenset({"оффер", "отказ", "закрыта", "отсеяна_авто"})
TERMINAL_APPLICATION_STATUSES: frozenset[str] = frozenset({"оффер", "отказ"})


def advance_status(
    old: str | None,
    new: str | None,
    rank: dict[str, int],
    terminal: frozenset[str],
) -> str | None:
    """Переход только вперёд: вернуть новый статус или None (без изменений).

    - пустой/неизвестный new -> None;
    - old терминальный (оффер/отказ/...) -> None;
    - old пустой/неизвестный -> new;
    - иначе только если rank[new] > rank[old].
    """
    old = (old or "").strip()
    new = (new or "").strip()
    if not new or new not in rank:
        return None
    if old in terminal:
        return None
    if old not in rank:
        return new
    return new if rank[new] > rank[old] else None
