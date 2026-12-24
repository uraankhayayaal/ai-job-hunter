"""LLM-задачи: классификация (3 слоя + fit_score), cover letter, критика резюме,
сводка требований.

Детерминированный режим: `client.enabled=False` -> задачи возвращают пустой
результат (без исключения), цикл продолжает работу без LLM.

Классификация валидируется тем же контрактом, что и merge_classified
(id обязателен, fit_score 1..10); галлюцинированные id (не во входных данных)
отсекаются в skipped.
"""
from __future__ import annotations

from typing import Any, Protocol

from core.llm import prompts
from core.llm.client import LLMError
from core.merge_classified import merge as merge_classified


class LLM(Protocol):
    """Минимальный интерфейс LLM-клиента для задач (duck typing / mock).

    `enabled` — read-only property (совместимо и с property, и с обычным
    settable-атрибутом мок).
    """

    @property
    def enabled(self) -> bool: ...

    def chat(self, messages: list[dict[str, str]]) -> str: ...

    def chat_json(self, messages: list[dict[str, str]]) -> Any: ...


def classify_vacancies(
    details: list[dict],
    client: LLM,
    resume_context: str = "",
    resume_slot: str = "R1",
    batch_size: int = 10,
) -> tuple[list[dict], list[dict]]:
    """Классификация деталей -> (classified, skipped).

    Батчинг по batch_size; валидация через merge_classified; отсекаются id,
    отсутствующие во входных данных. Детерминированный режим -> ([], []).
    """
    if not client.enabled or not details:
        return [], []
    known_ids = {str(d.get("id", "")).strip() for d in details}
    classified: list[dict] = []
    skipped: list[dict] = []
    for i in range(0, len(details), batch_size):
        batch = details[i:i + batch_size]
        label = f"batch_{i // batch_size}"
        messages = prompts.classify_messages(batch, resume_context, resume_slot)
        try:
            raw = client.chat_json(messages)
        except LLMError as e:
            skipped.append({"file": label, "reason": f"LLM error: {e}"})
            continue
        if not isinstance(raw, list):
            skipped.append({"file": label, "reason": "LLM вернул не массив"})
            continue
        merged, batch_skipped = merge_classified([(label, raw)])
        for obj in merged:
            if obj["id"] in known_ids:
                classified.append(obj)
            else:
                batch_skipped.append({"file": label, "id": obj["id"],
                                      "reason": "id не найден во входных данных"})
        skipped.extend(batch_skipped)
    return classified, skipped


def write_cover_letter(vacancy: dict, resume_context: str, client: LLM,
                       max_chars: int = 1500) -> str:
    """Сопроводительное письмо. Детерминированный режим / ошибка -> ''."""
    if not client.enabled:
        return ""
    messages = prompts.cover_letter_messages(vacancy, resume_context, max_chars)
    try:
        return client.chat(messages).strip()[:max_chars]
    except LLMError:
        return ""


def critique_resume(resume_text: str, requirements: list[str], client: LLM) -> str:
    """Критика резюме по требованиям. Детерминированный режим / ошибка -> ''."""
    if not client.enabled or not resume_text:
        return ""
    messages = prompts.critique_messages(resume_text, requirements)
    try:
        return client.chat(messages).strip()
    except LLMError:
        return ""


def summarize_requirements(details: list[dict], resume_context: str, client: LLM) -> str:
    """Сводка требований. Детерминированный режим / ошибка -> ''."""
    if not client.enabled or not details:
        return ""
    messages = prompts.summary_messages(details, resume_context)
    try:
        return client.chat(messages).strip()
    except LLMError:
        return ""
