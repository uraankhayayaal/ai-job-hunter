"""Ролевые профили и слоты резюме.

Слоты резюме параметризуются по ролям (developer / pm / qa / devops). Для каждой
роли — дефолтный набор ключевых слов (strong/medium). Явные слова слота имеют
приоритет над дефолтами роли:

  1. resumes[slot].keywords (таблица resumes / data/resumes.json);
  2. config.triage.keywords[slot];
  3. дефолты роли (role = resumes[slot].role или config.triage.slot_roles[slot]
     или developer).

Модуль без внешних зависимостей (stdlib), чтобы его можно было использовать и в
личном пайплайне (системный python3), и в SaaS (core).
"""
from __future__ import annotations

DEFAULT_ROLE = "developer"

ROLES: tuple[str, ...] = ("developer", "pm", "qa", "devops")

# Дефолтные наборы ключевых слов по ролям (word-boundary, case-insensitive).
ROLE_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "developer": {
        "strong": [
            "python", "golang", "go", "java", "backend", "api", "sql", "разработка",
        ],
        "medium": [
            "docker", "kubernetes", "kafka", "redis", "postgres", "postgresql",
            "микросервис", "инженер", "git",
        ],
    },
    "pm": {
        "strong": [
            "product manager", "менеджер продукта", "roadmap", "продукт",
            "stakeholder",
        ],
        "medium": [
            "бэклог", "метрики", "аналитика", "команда", "запуск", "growth",
            "research",
        ],
    },
    "qa": {
        "strong": [
            "qa", "quality", "тестирование", "automation", "автоматизация",
            "selenium", "pytest",
        ],
        "medium": [
            "ручное", "regression", "баг", "тест-кейс", "инженер", "ci",
        ],
    },
    "devops": {
        "strong": [
            "devops", "sre", "инфраструктура", "ci/cd", "terraform", "kubernetes",
            "site reliability",
        ],
        "medium": [
            "docker", "cloud", "monitoring", "oncall", "инженер", "linux", "ansible",
        ],
    },
}


def _norm(kw: dict) -> dict[str, list[str]]:
    """Нормализация набора слов: {'strong': [...], 'medium': [...]}."""
    return {
        "strong": list(kw.get("strong", [])),
        "medium": list(kw.get("medium", [])),
    }


def role_keywords(role: str, cfg: dict | None = None) -> dict[str, list[str]]:
    """Дефолтный набор слов роли (с учётом override из config triage.role_keywords)."""
    cfg = cfg or {}
    base = ROLE_KEYWORDS.get(role, ROLE_KEYWORDS[DEFAULT_ROLE])
    overrides = cfg.get("triage", {}).get("role_keywords", {}).get(role, {})
    return {
        "strong": list(overrides.get("strong", base.get("strong", []))),
        "medium": list(overrides.get("medium", base.get("medium", []))),
    }


def resolve_keywords(slot: str, resumes: dict, cfg: dict) -> dict[str, list[str]]:
    """Ключевые слова слота: явные (resumes[slot].keywords / config.triage.keywords)
    иначе дефолты роли."""
    triage_cfg = cfg.get("triage", {})
    slot_info = resumes.get(slot) or {}
    explicit = slot_info.get("keywords") or triage_cfg.get("keywords", {}).get(slot)
    if explicit:
        return _norm(explicit)
    role = (
        slot_info.get("role")
        or triage_cfg.get("slot_roles", {}).get(slot)
        or DEFAULT_ROLE
    )
    return role_keywords(role, cfg)


def list_slots(resumes: dict, cfg: dict) -> list[str]:
    """Активные слоты резюме: ключи таблицы resumes иначе ключи
    config.triage.keywords иначе config.triage.slot_roles иначе ['R1']."""
    if resumes:
        return list(resumes.keys())
    triage_cfg = cfg.get("triage", {})
    slots = list(triage_cfg.get("keywords", {}).keys())
    if not slots:
        slots = list(triage_cfg.get("slot_roles", {}).keys())
    return slots or ["R1"]
