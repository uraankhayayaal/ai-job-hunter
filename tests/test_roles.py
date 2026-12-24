"""Тесты ролевых профилей и слотов резюме (core/roles.py).

Дефолтные наборы слов по ролям, приоритет явных слов слота над дефолтами роли,
определение активных слотов (resumes -> config.keywords -> config.slot_roles -> R1).
"""
from __future__ import annotations

from core.roles import (
    DEFAULT_ROLE,
    ROLES,
    list_slots,
    resolve_keywords,
    role_keywords,
)

# ------------------------------------------------------------------- role_keywords

def test_role_keywords_defaults():
    kw = role_keywords("developer")
    assert "go" in kw["strong"]
    assert "docker" in kw["medium"]


def test_role_keywords_all_roles_present():
    for role in ROLES:
        kw = role_keywords(role)
        assert set(kw) == {"strong", "medium"}
        assert isinstance(kw["strong"], list)
        assert isinstance(kw["medium"], list)


def test_role_keywords_unknown_falls_back_to_default():
    kw = role_keywords("nonexistent")
    assert kw == role_keywords(DEFAULT_ROLE)


def test_role_keywords_config_override():
    cfg = {
        "triage": {
            "role_keywords": {
                "qa": {"strong": ["custom-qa"], "medium": []},
            }
        }
    }
    kw = role_keywords("qa", cfg)
    assert kw["strong"] == ["custom-qa"]
    assert kw["medium"] == []


def test_role_keywords_config_override_partial():
    # override только strong -> medium берётся из дефолтов
    cfg = {"triage": {"role_keywords": {"qa": {"strong": ["x"]}}}}
    kw = role_keywords("qa", cfg)
    assert kw["strong"] == ["x"]
    assert kw["medium"] == role_keywords("qa")["medium"]


# ------------------------------------------------------------------- resolve_keywords

def test_resolve_explicit_from_resumes():
    resumes = {"R1": {"keywords": {"strong": ["a"], "medium": ["b"]}}}
    kw = resolve_keywords("R1", resumes, {})
    assert kw == {"strong": ["a"], "medium": ["b"]}


def test_resolve_explicit_from_config():
    cfg = {"triage": {"keywords": {"R1": {"strong": ["c"], "medium": ["d"]}}}}
    kw = resolve_keywords("R1", {}, cfg)
    assert kw == {"strong": ["c"], "medium": ["d"]}


def test_resolve_resumes_keywords_beat_config():
    resumes = {"R1": {"keywords": {"strong": ["a"]}}}
    cfg = {"triage": {"keywords": {"R1": {"strong": ["c"]}}}}
    kw = resolve_keywords("R1", resumes, cfg)
    assert kw["strong"] == ["a"]


def test_resolve_fallback_to_role_default():
    # нет явных слов -> дефолты роли developer
    kw = resolve_keywords("R1", {}, {})
    assert kw == role_keywords("developer")


def test_resolve_role_from_resumes():
    resumes = {"pm1": {"role": "pm"}}
    kw = resolve_keywords("pm1", resumes, {})
    assert kw == role_keywords("pm")


def test_resolve_role_from_config_slot_roles():
    cfg = {"triage": {"slot_roles": {"qa1": "qa"}}}
    kw = resolve_keywords("qa1", {}, cfg)
    assert kw == role_keywords("qa")


def test_resolve_resumes_role_beats_config_slot_roles():
    resumes = {"s": {"role": "pm"}}
    cfg = {"triage": {"slot_roles": {"s": "qa"}}}
    kw = resolve_keywords("s", resumes, cfg)
    assert kw == role_keywords("pm")


def test_resolve_empty_explicit_falls_back():
    # пустые явные слова ({} / []) не считаются явными -> дефолты роли
    kw = resolve_keywords("R1", {"R1": {"keywords": {}}}, {})
    assert kw == role_keywords("developer")
    kw = resolve_keywords("R1", {}, {"triage": {"keywords": {"R1": {}}}})
    assert kw == role_keywords("developer")


def test_resolve_normalizes_missing_medium():
    kw = resolve_keywords("R1", {"R1": {"keywords": {"strong": ["x"]}}}, {})
    assert kw == {"strong": ["x"], "medium": []}


# ------------------------------------------------------------------- list_slots

def test_list_slots_from_resumes():
    assert list_slots({"backend": {}, "pm": {}}, {}) == ["backend", "pm"]


def test_list_slots_from_config_keywords():
    cfg = {"triage": {"keywords": {"R1": {}, "R2": {}}}}
    assert list_slots({}, cfg) == ["R1", "R2"]


def test_list_slots_from_config_slot_roles():
    cfg = {"triage": {"slot_roles": {"a": "qa", "b": "pm"}}}
    assert list_slots({}, cfg) == ["a", "b"]


def test_list_slots_resumes_beat_config():
    cfg = {"triage": {"keywords": {"R1": {}, "R2": {}}}}
    assert list_slots({"x": {}}, cfg) == ["x"]


def test_list_slots_keywords_beat_slot_roles():
    cfg = {"triage": {"keywords": {"R1": {}}, "slot_roles": {"a": "qa"}}}
    assert list_slots({}, cfg) == ["R1"]


def test_list_slots_fallback_r1():
    assert list_slots({}, {}) == ["R1"]
