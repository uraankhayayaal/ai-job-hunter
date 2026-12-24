"""Тесты импорта CSV -> SQL (core.migrate_csv)."""
import json
import os

import pytest
from sqlalchemy import delete, text

from core.migrate_csv import _db_url_from_env, import_csv_to_sql
from core.sql_schema import core_metadata
from core.workspace import Workspace

USER_ID = 7777

VAC_FIELDS = [
    "id", "резюме", "найдено", "исследовано", "компания", "вакансия", "url",
    "вилка", "формат", "релевантность", "fit_score", "важное", "треб_общие",
    "треб_ключевые", "треб_нишевые", "статус", "топ10", "отклик",
    "повтор_не_ранее", "примечания",
]
APP_FIELDS = [
    "вакансия_id", "резюме", "дата", "компания", "вакансия",
    "гипотеза", "кастомизация", "статус", "примечания",
]
RES_FIELDS = [
    "дата", "id", "резюме", "компания", "вакансия", "треб_общие",
    "треб_ключевые", "треб_нишевые", "вилка", "формат", "релевантность", "топ10",
]

PROFILE_MD = """# Профиль

## Исключённые компании

| Компания | Employer ID | Причина | С |
|---|---|---|---|
| ООО Ромашка | 123456 | не подходит | 2024-01-01 |

## Резюме

| Слот | Хэш |
|---|---|
| R1 | `abc123def456abc123def456` |
| R2 | `def456abc123def456abc123` |
"""


def _line(fields: list[str]) -> str:
    return ",".join(fields) + "\n"


def _write_sample_data(data_dir) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    vac_rows = [
        ["111", "R1", "2024-01-01", "2024-01-02", "Компания А", "Backend Go",
         "https://hh.ru/vacancy/111", "100-150k", "remote", "высокая", "8",
         "Go;Postgres", "Go", "LLM", "", "рассматриваю", "да", "", "", ""],
        ["222", "R2", "2024-01-03", "", "Компания Б", "PHP Laravel",
         "https://hh.ru/vacancy/222", "", "", "не оценена", "", "", "", "", "",
         "не просмотрена", "", "", "", ""],
    ]
    (data_dir / "vacancies.csv").write_text(
        ",".join(VAC_FIELDS) + "\n" + "".join(_line(r) for r in vac_rows),
        encoding="utf-8",
    )
    app_rows = [
        ["111", "R1", "2024-01-05", "Компания А", "Backend Go", "проверка", "",
         "отправлен", ""],
    ]
    (data_dir / "applications.csv").write_text(
        ",".join(APP_FIELDS) + "\n" + "".join(_line(r) for r in app_rows),
        encoding="utf-8",
    )
    res_rows = [
        ["2024-01-02", "111", "R1", "Компания А", "Backend Go", "Go;Postgres",
         "Go", "LLM", "100-150k", "remote", "высокая", "да"],
    ]
    (data_dir / "vacancies_research.csv").write_text(
        ",".join(RES_FIELDS) + "\n" + "".join(_line(r) for r in res_rows),
        encoding="utf-8",
    )
    (data_dir / "state.json").write_text(
        json.dumps(
            {"version": 1, "updated": "2024-01-06",
             "processed": {"R1": ["111", "222"], "R2": ["222"]}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (data_dir / "PROFILE.md").write_text(PROFILE_MD, encoding="utf-8")


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


@pytest.fixture
def sample_data(tmp_path):
    d = tmp_path / "data"
    _write_sample_data(d)
    return d


@pytest.fixture
def sql_target():
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    ws = Workspace(user_id=USER_ID, db_url=url)
    try:
        with ws.storage.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        ws.close()
        pytest.skip(f"Postgres недоступен: {e}")
    with ws.storage.engine.begin() as conn:
        core_metadata.create_all(conn)
        for t in core_metadata.tables.values():
            if "user_id" in t.c:
                conn.execute(delete(t).where(t.c.user_id == USER_ID))
    yield url, ws
    ws.close()


# ------------------------------------------------------------------ без БД
def test_import_dry_run(sample_data):
    report = import_csv_to_sql(
        sample_data, "postgresql+psycopg://fake:fake@localhost:5432/fake",
        USER_ID, dry_run=True,
    )
    assert report["dry_run"] is True
    assert report["written"] is False
    c = report["counts"]
    assert c["vacancies"] == 2
    assert c["applications"] == 1
    assert c["research"] == 1
    assert c["state_processed"] == 3
    assert c["excluded_companies"] == 1
    assert c["resume_hashes"] == 2


def test_db_url_from_env(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST", "h")
    monkeypatch.setenv("POSTGRES_PORT", "5433")
    monkeypatch.setenv("POSTGRES_USER", "u")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p")
    monkeypatch.setenv("POSTGRES_DB", "d")
    assert _db_url_from_env() == "postgresql+psycopg://u:p@h:5433/d"
    monkeypatch.delenv("POSTGRES_DB")
    assert _db_url_from_env() is None


# ------------------------------------------------------------------ с БД
def test_import_writes_sql(sample_data, sql_target):
    url, ws = sql_target
    report = import_csv_to_sql(sample_data, url, USER_ID)
    assert report["written"] is True
    assert report["research_imported"] == 1
    assert report["research_skipped_existing"] == 0

    st = ws.storage
    vac = st.load_vacancies()
    assert len(vac) == 2
    v111 = next(v for v in vac if v["id"] == "111" and v["резюме"] == "R1")
    assert v111["компания"] == "Компания А"
    assert v111["fit_score"] == "8"
    assert v111["статус"] == "рассматриваю"
    assert v111["source"] == "hh"

    app = st.load_applications()
    assert len(app) == 1
    assert app[0]["вакансия_id"] == "111"
    assert app[0]["статус"] == "отправлен"

    res = st.load_research()
    assert len(res) == 1
    assert res[0]["id"] == "111"
    assert res[0]["компания"] == "Компания А"

    state = st.load_state()
    assert sorted(state["processed"]["R1"]) == ["111", "222"]
    assert state["processed"]["R2"] == ["222"]

    excluded = st.load_excluded_companies()
    assert len(excluded) == 1
    assert excluded[0]["name"] == "ООО Ромашка"

    hashes = st.load_resume_hashes()
    assert hashes.get("R1") == "abc123def456abc123def456"
    assert hashes.get("R2") == "def456abc123def456abc123"


def test_import_idempotent_research(sample_data, sql_target):
    url, ws = sql_target
    import_csv_to_sql(sample_data, url, USER_ID)
    # повтор: research не дублируется, остальное — replace/upsert (идемпотентно)
    report2 = import_csv_to_sql(sample_data, url, USER_ID)
    assert report2["research_imported"] == 0
    assert report2["research_skipped_existing"] == 1
    assert len(ws.storage.load_research()) == 1
    assert len(ws.storage.load_vacancies()) == 2
    assert len(ws.storage.load_applications()) == 1
