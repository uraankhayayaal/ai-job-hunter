"""Тесты core-слоя данных: CsvStorage (и SqlStorage, если есть БД).

CSV-тесты работают на tmp_path без внешних зависимостей. SQL-тесты требуют
Postgres (POSTGRES_* из conftest) и пропускаются, если БД недоступна.
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from core.models import DEFAULT_SOURCE
from core.storage import get_storage
from core.storage.csv import CsvStorage
from core.workspace import Workspace

# ------------------------------------------------------------------- вакансии

def test_load_vacancies_empty(csv_storage):
    assert csv_storage.load_vacancies() == []


def test_upsert_and_load_vacancy(csv_storage):
    rows, created = csv_storage.upsert_vacancy({
        "id": "123", "резюме": "R1", "компания": "ACME", "вакансия": "Go dev",
        "статус": "не просмотрена", "найдено": "2026-12-01",
    })
    assert created is True
    assert len(rows) == 1
    got = csv_storage.find_vacancy("123", "R1")
    assert got is not None
    assert got["компания"] == "ACME"
    assert got["source"] == DEFAULT_SOURCE


def test_upsert_does_not_overwrite_with_empty(csv_storage):
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R1", "компания": "ACME"})
    # пустое значение не затирает существующее
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R1", "компания": ""})
    got = csv_storage.find_vacancy("1", "R1")
    assert got["компания"] == "ACME"


def test_upsert_updates_existing(csv_storage):
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R1", "статус": "не просмотрена"})
    rows, created = csv_storage.upsert_vacancy({"id": "1", "резюме": "R1", "статус": "рассматриваю"})
    assert created is False
    assert csv_storage.find_vacancy("1", "R1")["статус"] == "рассматриваю"


def test_vacancy_key_per_resume(csv_storage):
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R1", "компания": "A"})
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R2", "компания": "B"})
    assert len(csv_storage.load_vacancies()) == 2
    assert csv_storage.find_vacancy("1", "R1")["компания"] == "A"
    assert csv_storage.find_vacancy("1", "R2")["компания"] == "B"


def test_load_vacancies_filter_resume(csv_storage):
    csv_storage.upsert_vacancy({"id": "1", "резюме": "R1"})
    csv_storage.upsert_vacancy({"id": "2", "резюме": "R2"})
    assert [r["id"] for r in csv_storage.load_vacancies(resume="R1")] == ["1"]


# ------------------------------------------------------------------- отклики

def test_application_upsert_and_latest(csv_storage):
    csv_storage.upsert_application({
        "вакансия_id": "10", "резюме": "R1", "дата": "2026-12-01", "статус": "отправлен",
    })
    csv_storage.upsert_application({
        "вакансия_id": "10", "резюме": "R1", "дата": "2026-12-05", "статус": "просмотрен",
    })
    latest = csv_storage.latest_application("10")
    assert latest is not None
    assert latest["дата"] == "2026-12-05"
    assert len(csv_storage.load_applications()) == 2


def test_application_key_includes_date(csv_storage):
    csv_storage.upsert_application({"вакансия_id": "1", "резюме": "R1", "дата": "2026-01-01"})
    csv_storage.upsert_application({"вакансия_id": "1", "резюме": "R1", "дата": "2026-02-01"})
    assert len(csv_storage.load_applications()) == 2


# ------------------------------------------------------------------- research

def test_research_append_only(csv_storage):
    csv_storage.append_research_event({"дата": "2026-12-01", "id": "5", "резюме": "R1"})
    csv_storage.append_research_event({"дата": "2026-12-02", "id": "5", "резюме": "R1"})
    assert len(csv_storage.load_research()) == 2


# ------------------------------------------------------------------- state

def test_state_roundtrip(csv_storage):
    st = csv_storage.load_state()
    assert st["processed"]["R1"] == []
    csv_storage.mark_processed("R1", ["1", "2", "1"])
    st = csv_storage.load_state()
    assert st["processed"]["R1"] == ["1", "2"]  # без дублей, порядок сохранён


def test_state_save_full_replace(csv_storage):
    csv_storage.save_state(
        {"version": 1, "updated": "2026-12-01", "processed": {"R1": ["5", "6"]}}
    )
    st = csv_storage.load_state()
    assert st["processed"]["R1"] == ["5", "6"]


# ------------------------------------------------------------------- профиль

def test_profile_excluded_companies(csv_storage, csv_ws):
    (csv_ws.data_dir_path / "PROFILE.md").write_text(
        "# Профиль\n\n## Исключённые компании\n\n| Компания | ID | Причина | С даты |\n"
        "|---|---|---|---|\n| ACME Corp | 12345 | тест | 2026-01-01 |\n\n"
        "## Резюме\n\n| Слот | Хэш |\n|---|---|\n| R1 | `abc123def456abc123def456` |\n",
        encoding="utf-8",
    )
    excl = csv_storage.load_excluded_companies()
    assert len(excl) == 1
    assert excl[0]["name"] == "ACME Corp"
    hashes = csv_storage.load_resume_hashes()
    assert hashes.get("R1") == "abc123def456abc123def456"


def test_get_storage_returns_csv(csv_ws):
    assert isinstance(get_storage(csv_ws), CsvStorage)


# ------------------------------------------------------------------- резюме

def test_resumes_empty_by_default(csv_storage):
    assert csv_storage.load_resumes() == {}


def test_resume_upsert_and_load(csv_storage):
    rec = csv_storage.upsert_resume(
        "R1", role="developer", resume_hash="abc123",
        keywords={"strong": ["go"], "medium": ["backend"]}, title="Go dev",
    )
    assert rec["role"] == "developer"
    assert rec["resume_hash"] == "abc123"
    data = csv_storage.load_resumes()
    assert set(data) == {"R1"}
    assert data["R1"]["keywords"] == {"strong": ["go"], "medium": ["backend"]}
    assert data["R1"]["title"] == "Go dev"


def test_resume_upsert_partial_update(csv_storage):
    csv_storage.upsert_resume("R1", role="developer", resume_hash="h1")
    # частичное обновление: пустые значения не затирают
    csv_storage.upsert_resume("R1", title="New title")
    data = csv_storage.load_resumes()
    assert data["R1"]["role"] == "developer"
    assert data["R1"]["resume_hash"] == "h1"
    assert data["R1"]["title"] == "New title"


def test_resume_multiple_slots(csv_storage):
    csv_storage.upsert_resume("R1", role="developer")
    csv_storage.upsert_resume("R2", role="pm")
    data = csv_storage.load_resumes()
    assert data["R1"]["role"] == "developer"
    assert data["R2"]["role"] == "pm"


# ------------------------------------------------------------------- SQL (опц.)

def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


@pytest.fixture
def sql_ws():
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    ws = Workspace(user_id=999, db_url=url)
    try:
        with ws.storage.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        ws.close()
        pytest.skip(f"Postgres недоступен: {e}")
    yield ws
    ws.close()


@pytest.fixture
def sql_storage(sql_ws):
    from sqlalchemy import delete

    from core.sql_schema import core_metadata
    with sql_ws.storage.engine.begin() as conn:
        # гарантируем схему (checkfirst: не падает, если таблицы уже есть)
        core_metadata.create_all(conn)
        # изоляция: чистим данные тестового пользователя перед запуском
        for t in core_metadata.tables.values():
            if "user_id" in t.c:
                conn.execute(delete(t).where(t.c.user_id == sql_ws.user_id))
    return sql_ws.storage


def test_sql_vacancy_roundtrip(sql_storage):
    rows, created = sql_storage.upsert_vacancy({
        "id": "777", "резюме": "R1", "компания": "SQL Co", "статус": "не просмотрена",
        "найдено": "2026-12-01", "fit_score": "7",
    })
    assert created is True
    got = sql_storage.find_vacancy("777", "R1")
    assert got is not None
    assert got["компания"] == "SQL Co"
    assert got["fit_score"] == "7"
    assert got["source"] == DEFAULT_SOURCE


def test_sql_upsert_no_overwrite_empty(sql_storage):
    sql_storage.upsert_vacancy({"id": "778", "резюме": "R1", "компания": "Keep"})
    sql_storage.upsert_vacancy({"id": "778", "резюме": "R1", "компания": ""})
    assert sql_storage.find_vacancy("778", "R1")["компания"] == "Keep"


def test_sql_state_roundtrip(sql_storage):
    sql_storage.mark_processed("R1", ["10", "11", "10"])
    st = sql_storage.load_state()
    assert st["processed"]["R1"] == ["10", "11"]


def test_sql_save_state_full_replace(sql_storage):
    # регрессия: параметр save_state не должен затенять Table `state`
    sql_storage.save_state(
        {"version": 1, "updated": "2026-12-01", "processed": {"R1": ["20", "21"]}}
    )
    st = sql_storage.load_state()
    assert st["processed"]["R1"] == ["20", "21"]
    # повторная полная замена
    sql_storage.save_state(
        {"version": 1, "updated": "2026-12-02", "processed": {"R2": ["30"]}}
    )
    st = sql_storage.load_state()
    assert st["processed"]["R2"] == ["30"]
    assert st["processed"]["R1"] == []


def test_sql_profile_roundtrip(sql_storage):
    sql_storage.save_profile(
        excluded=[{"name": "X", "employer_id": "1", "reason": "t", "since": ""}],
        hashes={"R1": "deadbeef"},
    )
    assert sql_storage.load_excluded_companies()[0]["name"] == "X"
    assert sql_storage.load_resume_hashes() == {"R1": "deadbeef"}


# ------------------------------------------------------------------- резюме (SQL)

def test_sql_resumes_empty_by_default(sql_storage):
    assert sql_storage.load_resumes() == {}


def test_sql_resume_upsert_and_load(sql_storage):
    rec = sql_storage.upsert_resume(
        "R1", role="developer", resume_hash="abc123",
        keywords={"strong": ["go"], "medium": ["backend"]}, title="Go dev",
    )
    assert rec["role"] == "developer"
    assert rec["resume_hash"] == "abc123"
    data = sql_storage.load_resumes()
    assert set(data) == {"R1"}
    assert data["R1"]["keywords"] == {"strong": ["go"], "medium": ["backend"]}
    assert data["R1"]["title"] == "Go dev"


def test_sql_resume_partial_update(sql_storage):
    sql_storage.upsert_resume("R1", role="developer", resume_hash="h1")
    sql_storage.upsert_resume("R1", title="New title")
    data = sql_storage.load_resumes()
    assert data["R1"]["role"] == "developer"
    assert data["R1"]["resume_hash"] == "h1"
    assert data["R1"]["title"] == "New title"


def test_sql_resume_multiple_slots(sql_storage):
    sql_storage.upsert_resume("R1", role="developer")
    sql_storage.upsert_resume("R2", role="pm")
    data = sql_storage.load_resumes()
    assert data["R1"]["role"] == "developer"
    assert data["R2"]["role"] == "pm"


# ------------------------------------------- SQL: ранги статусов, триаж, топ-10

def test_sql_status_rank_forward_only(sql_storage):
    from core.status import (
        TERMINAL_VACANCY_STATUSES,
        VACANCY_STATUS_RANK,
        advance_status,
    )
    sql_storage.upsert_vacancy({"id": "1", "резюме": "R1", "статус": "не просмотрена"})
    # вперёд — разрешено и сохраняется в БД
    fwd = advance_status(
        "не просмотрена", "рассматриваю", VACANCY_STATUS_RANK, TERMINAL_VACANCY_STATUSES
    )
    assert fwd == "рассматриваю"
    sql_storage.upsert_vacancy({"id": "1", "резюме": "R1", "статус": fwd})
    assert sql_storage.find_vacancy("1", "R1")["статус"] == "рассматриваю"
    # назад — заблокировано
    back = advance_status(
        "рассматриваю", "не просмотрена", VACANCY_STATUS_RANK, TERMINAL_VACANCY_STATUSES
    )
    assert back is None
    # терминальный статус не меняется
    term = advance_status("оффер", "отказ", VACANCY_STATUS_RANK, TERMINAL_VACANCY_STATUSES)
    assert term is None


def test_sql_triage_exclusions(sql_storage):
    from core.triage_vacancies import triage_resume
    # обработанные ID и исключённые компании — из SQL-хранилища
    sql_storage.mark_processed("R1", ["111"])
    sql_storage.save_profile(
        excluded=[{"name": "BadCorp", "employer_id": "9", "reason": "t", "since": ""}],
        hashes={},
    )
    state = sql_storage.load_state()
    excluded = sql_storage.load_excluded_companies()
    items = [
        {"id": "111", "title": "Go dev", "company": "GoodCo"},
        {"id": "222", "title": "Go dev", "company": "BadCorp"},
        {"id": "333", "title": "Go dev", "company": "OtherCo"},
    ]
    res = triage_resume(items, "R1", {}, state, excluded)
    assert [c["id"] for c in res["candidates"]] == ["333"]
    reasons = {e["id"]: e["reason"] for e in res["excluded"]}
    assert reasons == {"111": "processed", "222": "excluded_company"}


def test_sql_pick_top10(sql_storage):
    from core.pick_top10 import pick
    for i, fs in enumerate([5, 9, 3, 7], start=1):
        sql_storage.upsert_vacancy({
            "id": str(i), "резюме": "R1", "статус": "рассматриваю",
            "fit_score": str(fs), "компания": f"C{i}",
        })
    result = pick("R1", 2, sql_storage)
    assert result["picked"] == 2
    assert result["picked_ids"] == ["2", "4"]  # fit 9, затем 7
    rows = {r["id"]: r for r in sql_storage.load_vacancies("R1")}
    assert rows["2"]["топ10"] == "да"
    assert rows["4"]["топ10"] == "да"
    assert rows["1"]["топ10"] == "нет"
    assert rows["3"]["топ10"] == "нет"
