"""Тесты headless-цикла (core/cycle.py): композиция search→triage→fetch→pool→
классификация (LLM/детерминированная)→research→top10→JSON-отчёт.

MockSource (JobSource) + MockLLM (duck-typed) + CSV-Workspace. Без сети/браузера.
"""
from __future__ import annotations

import json

import pytest

from core.cycle import _deterministic_classified, run_cycle
from core.sources.base import CaptchaError, JobSource, SourceError
from core.workspace import Workspace

VAC_HEADER = (
    "id,резюме,найдено,исследовано,компания,вакансия,url,вилка,формат,"
    "релевантность,fit_score,важное,треб_общие,треб_ключевые,треб_нишевые,"
    "статус,топ10,отклик,повтор_не_ранее,примечания\n"
)
APP_HEADER = (
    "вакансия_id,резюме,дата,компания,вакансия,гипотеза,кастомизация,статус,примечания\n"
)
RESEARCH_HEADER = (
    "дата,id,резюме,компания,вакансия,треб_общие,треб_ключевые,треб_нишевые,"
    "вилка,формат,релевантность,топ10\n"
)

TEST_CFG = {
    "triage": {
        "keywords": {
            "R1": {"strong": ["go", "ai"], "medium": ["backend", "python"]},
            "R2": {"strong": ["php"], "medium": ["laravel"]},
        },
        "max_fetch_queue": 50,
    },
    "applications": {"top_n_per_resume": 3},
    "research": {"batch_size": 10},
}

# Поиск: id 1 (go+backend=3), id 2 (ai=2), id 3 (go+python=3), id 4 (0)
ITEMS = [
    {"id": "1", "source": "hh", "company": "Acme",
     "title": "Senior Go Backend Engineer", "url": "u1", "salary": "не указана"},
    {"id": "2", "source": "hh", "company": "Beta",
     "title": "AI ML Engineer", "url": "u2", "salary": "не указана"},
    {"id": "3", "source": "hh", "company": "Gamma",
     "title": "Go Python Developer", "url": "u3", "salary": "не указана"},
    {"id": "4", "source": "hh", "company": "Delta",
     "title": "Accountant", "url": "u4", "salary": "не указана"},
]
# Детали только для id 1,2,3 (id 4 не собирается)
DETAILS = [
    {"id": "1", "source": "hh", "company": "Acme", "title": "Senior Go Backend Engineer",
     "url": "u1", "salary": "100000–150000 ₽", "loc": "Москва", "cond": "удалённо",
     "remote": True, "req": "go", "resp": "r", "offer": "o", "skills": "s"},
    {"id": "2", "source": "hh", "company": "Beta", "title": "AI ML Engineer",
     "url": "u2", "salary": "не указана", "loc": "СПб", "cond": "офис",
     "remote": False, "req": "ai", "resp": "r", "offer": "o", "skills": "s"},
    {"id": "3", "source": "hh", "company": "Gamma", "title": "Go Python Developer",
     "url": "u3", "salary": "80000–120000 ₽", "loc": "Казань", "cond": "гибрид",
     "remote": False, "req": "go python", "resp": "r", "offer": "o", "skills": "s"},
]


class MockSource(JobSource):
    """JobSource с фиксированными поиском/деталью (без сети)."""

    name = "mock"

    def __init__(self, items, details, resume_texts=None, search_error=None):
        self._items = items
        self._details = details
        self._resume_texts = resume_texts or {}
        self._search_error = search_error
        self.searched: list[str] = []
        self.fetched: list[list[str]] = []

    @property
    def capabilities(self) -> dict[str, bool]:
        return {"search": True, "fetch_details": True,
                "resume": bool(self._resume_texts)}

    def search(self, resume_slot, page=0, per_page=50, **kw):
        self.searched.append(resume_slot)
        if self._search_error is not None:
            raise self._search_error
        return self._items

    def fetch_details(self, ids):
        self.fetched.append(list(ids))
        idset = {str(i) for i in ids}
        return [d for d in self._details if str(d.get("id", "")) in idset]

    def resume_text(self, slot):
        return self._resume_texts.get(slot, "")


class MockLLM:
    """Duck-typed mock LLM (fixed JSON-ответы, считает вызовы)."""

    def __init__(self, *, enabled=True, json_results=None):
        self.enabled = enabled
        self._json_results = list(json_results or [])
        self.calls = 0

    def chat(self, messages):
        self.calls += 1
        return ""

    def chat_json(self, messages):
        self.calls += 1
        if self._json_results:
            return self._json_results.pop(0)
        return []


@pytest.fixture
def cycle_ws(tmp_path):
    """CSV-Workspace с config.json (triage-ключи, top_n, batch_size)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "vacancies.csv").write_text(VAC_HEADER, encoding="utf-8")
    (data_dir / "applications.csv").write_text(APP_HEADER, encoding="utf-8")
    (data_dir / "vacancies_research.csv").write_text(RESEARCH_HEADER, encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps(TEST_CFG), encoding="utf-8")
    return Workspace(user_id=1, root=tmp_path, data_dir=data_dir)


# --- детерминированный режим (без LLM) --------------------------------------

def test_run_cycle_deterministic(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    report = run_cycle(cycle_ws, src)
    assert report["source"] == "mock"
    assert report["llm_enabled"] is False
    assert report["generated"]
    r1 = report["resumes"]["R1"]
    assert r1["search_total"] == 4
    assert r1["triage"]["candidates"] == 4
    assert r1["fetched"] == 3
    assert r1["pool"]["created"] == 4
    assert r1["classified"] == 3
    assert r1["research"] == 3
    assert r1["top10"]["picked"] == 3
    assert r1["top10"]["picked_ids"] == ["1", "3", "2"]


def test_run_cycle_deterministic_persists(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    run_cycle(cycle_ws, src)
    rows = cycle_ws.storage.load_vacancies("R1")
    by_id = {r["id"]: r for r in rows}
    assert by_id["1"]["статус"] == "рассматриваю"
    assert by_id["1"]["fit_score"] == "3"
    assert by_id["1"]["топ10"] == "да"
    assert by_id["4"]["статус"] == "не просмотрена"  # не собрана
    assert by_id["4"]["топ10"] == ""


def test_run_cycle_top_override(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    report = run_cycle(cycle_ws, src, resumes=("R1",), top=1)
    assert report["resumes"]["R1"]["top10"]["picked"] == 1
    assert report["resumes"]["R1"]["top10"]["picked_ids"] == ["1"]


# --- LLM-режим ----------------------------------------------------------------

def test_run_cycle_llm(cycle_ws):
    src = MockSource(ITEMS, DETAILS, resume_texts={"R1": "Резюме R1"})
    llm = MockLLM(json_results=[[
        {"id": "1", "req_common": "go", "req_key": "backend", "req_niche": "",
         "relevance": "высокая", "important": "x", "fit_score": 9},
        {"id": "2", "req_common": "ai", "req_key": "ml", "req_niche": "",
         "relevance": "средняя", "important": "", "fit_score": 5},
        {"id": "3", "req_common": "go", "req_key": "python", "req_niche": "",
         "relevance": "высокая", "important": "", "fit_score": 7},
    ]])
    report = run_cycle(cycle_ws, src, llm)
    assert report["llm_enabled"] is True
    assert llm.calls >= 1
    r1 = report["resumes"]["R1"]
    assert r1["classified"] == 3
    assert r1["research"] == 3
    assert r1["top10"]["picked_ids"] == ["1", "3", "2"]  # fit 9,7,5


def test_run_cycle_llm_disabled_falls_back(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    llm = MockLLM(enabled=False)
    report = run_cycle(cycle_ws, src, llm)
    assert report["llm_enabled"] is False
    assert llm.calls == 0  # детерминированный режим
    assert report["resumes"]["R1"]["classified"] == 3


# --- ошибки и сериализация ----------------------------------------------------

def test_run_cycle_search_error(cycle_ws):
    src = MockSource(ITEMS, DETAILS, search_error=SourceError("boom"))
    report = run_cycle(cycle_ws, src, resumes=("R1",))
    assert "error" in report["resumes"]["R1"]
    assert "boom" in report["resumes"]["R1"]["error"]


def test_run_cycle_both_resumes(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    report = run_cycle(cycle_ws, src)
    assert set(report["resumes"]) == {"R1", "R2"}
    # R2: нет совпадений по ключам php/laravel -> топ10 пуст
    assert report["resumes"]["R2"]["top10"]["picked"] == 0


def test_report_serializable(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    report = run_cycle(cycle_ws, src)
    s = json.dumps(report, ensure_ascii=False)
    assert "R1" in s and "top10" in s


# --- on_step (прогресс/SSE) ----------------------------------------------------

def test_run_cycle_on_step(cycle_ws):
    src = MockSource(ITEMS, DETAILS)
    steps: list[tuple[str, str | None, dict]] = []
    report = run_cycle(cycle_ws, src, resumes=("R1",),
                       on_step=lambda s, r, p: steps.append((s, r, p)))
    r1_steps = [s for s, r, _ in steps if r == "R1"]
    assert r1_steps == ["search", "triage", "fetch", "pool", "classify",
                        "research", "top10"]
    assert steps[-1][0] == "done"
    assert steps[-1][1] is None
    assert steps[-1][2] is report
    assert report["resumes"]["R1"]["top10"]["picked"] == 3


def test_run_cycle_on_step_error(cycle_ws):
    src = MockSource(ITEMS, DETAILS, search_error=SourceError("boom"))
    steps: list[tuple[str, str | None, dict]] = []
    report = run_cycle(cycle_ws, src, resumes=("R1",),
                       on_step=lambda s, r, p: steps.append((s, r, p)))
    err = [s for s in steps if s[0] == "error"]
    assert len(err) == 1
    assert err[0][1] == "R1"
    assert "boom" in err[0][2]["error"]
    assert steps[-1][0] == "done"
    assert "error" in report["resumes"]["R1"]


def test_run_cycle_captcha_propagates(cycle_ws):
    class CaptchaSource(MockSource):
        def search(self, resume_slot, page=0, per_page=50, **kw):
            raise CaptchaError("капча")

    with pytest.raises(CaptchaError):
        run_cycle(cycle_ws, CaptchaSource(ITEMS, DETAILS), resumes=("R1",))


# --- _deterministic_classified ------------------------------------------------

def test_deterministic_classified():
    triage = {"candidates": [
        {"id": "1", "score": 5},
        {"id": "2", "score": 3},
        {"id": "3", "score": 1},
        {"id": "4", "score": 0},
    ]}
    details_by_id = {"1": {}, "2": {}, "3": {}}  # id 4 не собран
    out = _deterministic_classified(triage, details_by_id)
    by_id = {o["id"]: o for o in out}
    assert set(by_id) == {"1", "2", "3"}  # id 4 исключён (не в деталях)
    assert by_id["1"]["fit_score"] == 5 and by_id["1"]["relevance"] == "высокая"
    assert by_id["2"]["fit_score"] == 3 and by_id["2"]["relevance"] == "средняя"
    assert by_id["3"]["fit_score"] == 1 and by_id["3"]["relevance"] == "низкая"
