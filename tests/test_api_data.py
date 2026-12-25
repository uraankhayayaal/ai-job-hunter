"""API data-тесты (Task 2): вакансии/отклики/research/профиль/резюме/циклы/дашборд.

Изоляция по user_id: каждый тест регистрирует своего пользователя и сидит
данные через core SqlStorage (тот же engine, что и API). Требуют Postgres;
пропускаются, если БД недоступна.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, text

from backend.app.config import get_settings
from backend.app.db import get_engine
from backend.app.main import app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from core.sql_schema import core_metadata, cycles
from core.stats import iso_week_start
from core.storage.sql import SqlStorage
from core.workspace import Workspace


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


def _email() -> str:
    return f"user_{uuid.uuid4().hex[:12]}@example.com"


@pytest.fixture
def client():
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    engine = create_engine(url, future=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        engine.dispose()
        pytest.skip(f"Postgres недоступен: {e}")
    Base.metadata.create_all(engine)
    core_metadata.create_all(engine)
    reset_auth_limiter()
    with TestClient(app) as c:
        yield c
    engine.dispose()


def _register(client: TestClient, password: str = "secret-pass-123") -> tuple[dict, int]:
    """Зарегистрировать пользователя, вернуть (tokens, user_id)."""
    email = _email()
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    tokens = r.json()
    me = client.get("/auth/me", headers=_auth_header(tokens))
    assert me.status_code == 200, me.text
    return tokens, me.json()["id"]


def _auth_header(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _storage_for(user_id: int) -> SqlStorage:
    """SqlStorage пользователя (тот же engine, что и API)."""
    ws = Workspace(user_id=user_id, db_url=get_settings().database_url)
    return SqlStorage(ws, engine=get_engine())


def _vacancy(vid: str, slot: str = "R1", **over) -> dict:
    row = {
        "source": "hh", "id": vid, "резюме": slot,
        "найдено": "2026-12-01", "исследовано": "",
        "компания": "Acme", "вакансия": "Senior Go Developer",
        "url": f"https://hh.ru/vacancy/{vid}", "вилка": "250000-350000",
        "формат": "remote", "релевантность": "высокая", "fit_score": "9",
        "важное": "Go, Kubernetes", "треб_общие": "Go; SQL",
        "треб_ключевые": "Kubernetes", "треб_нишевые": "eBPF",
        "статус": "проанализирована", "топ10": "", "отклик": "",
        "повтор_не_ранее": "", "примечания": "",
    }
    row.update(over)
    return row


def _application(vid: str, slot: str = "R1", **over) -> dict:
    row = {
        "source": "hh", "вакансия_id": vid, "резюме": slot, "дата": "2026-12-03",
        "компания": "Acme", "вакансия": "Senior Go Developer",
        "гипотеза": "высокий fit", "кастомизация": "акцент на Go",
        "статус": "отправлен", "примечания": "",
    }
    row.update(over)
    return row


# ------------------------------------------------------------------ вакансии
def test_vacancies_list_empty(client):
    tokens, uid = _register(client)
    r = client.get("/vacancies", headers=_auth_header(tokens))
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == []
    assert body["total"] == 0


def test_vacancies_list_and_detail(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("111", "R1"))
    st.upsert_vacancy(_vacancy("222", "R2"))
    h = _auth_header(tokens)

    r = client.get("/vacancies", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert {i["id"] for i in body["items"]} == {"111", "222"}

    r = client.get("/vacancies/111", headers=h, params={"resume": "R1"})
    assert r.status_code == 200
    d = r.json()
    assert d["id"] == "111"
    assert d["company"] == "Acme"
    assert d["title"] == "Senior Go Developer"
    assert d["fit_score"] == 9
    assert d["status"] == "проанализирована"
    assert d["resume_slot"] == "R1"

    # другой слот -> 404
    r = client.get("/vacancies/111", headers=h, params={"resume": "R2"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_vacancies_filters(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("1", "R1", статус="отклик", топ10="да", релевантность="высокая"))
    st.upsert_vacancy(_vacancy("2", "R1", статус="закрыта", топ10="нет", релевантность="низкая"))
    st.upsert_vacancy(_vacancy("3", "R1", компания="Globex", вакансия="Backend Python"))
    h = _auth_header(tokens)

    assert client.get("/vacancies", headers=h, params={"status": "отклик"}).json()["total"] == 1
    assert client.get("/vacancies", headers=h, params={"top10": "да"}).json()["total"] == 1
    assert client.get("/vacancies", headers=h, params={"relevance": "низкая"}).json()["total"] == 1
    assert client.get("/vacancies", headers=h, params={"q": "globex"}).json()["total"] == 1
    assert client.get("/vacancies", headers=h, params={"q": "python"}).json()["total"] == 1


def test_vacancies_source_filter(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("h1", "R1", source="hh"))
    st.upsert_vacancy(_vacancy("h2", "R1", source="habr"))
    st.upsert_vacancy(_vacancy("h3", "R2", source="habr"))
    h = _auth_header(tokens)

    assert client.get("/vacancies", headers=h).json()["total"] == 3
    r = client.get("/vacancies", headers=h, params={"source": "hh"})
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["id"] == "h1"
    assert r.json()["items"][0]["source"] == "hh"
    r = client.get("/vacancies", headers=h, params={"source": "habr"})
    assert r.json()["total"] == 2
    assert {i["id"] for i in r.json()["items"]} == {"h2", "h3"}


def test_vacancies_pagination(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    for i in range(5):
        st.upsert_vacancy(_vacancy(str(i), "R1"))
    h = _auth_header(tokens)

    r = client.get("/vacancies", headers=h, params={"limit": 2, "offset": 0})
    body = r.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2
    assert body["limit"] == 2 and body["offset"] == 0

    r = client.get("/vacancies", headers=h, params={"limit": 2, "offset": 4})
    assert len(r.json()["items"]) == 1


def test_vacancies_patch_status_forward_only(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("111", "R1", статус="проанализирована"))
    h = _auth_header(tokens)

    # вперёд: проанализирована -> рассматриваю
    r = client.patch("/vacancies/111", headers=h, params={"resume": "R1"}, json={"status": "рассматриваю"})
    assert r.status_code == 200
    assert r.json()["status"] == "рассматриваю"

    # назад: рассматриваю -> не просмотрена (запрещено, статус не меняется)
    r = client.patch("/vacancies/111", headers=h, params={"resume": "R1"}, json={"status": "не просмотрена"})
    assert r.status_code == 200
    assert r.json()["status"] == "рассматриваю"

    # недопустимый статус -> 422
    r = client.patch("/vacancies/111", headers=h, params={"resume": "R1"}, json={"status": "несуществующий"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


def test_vacancies_patch_other_fields(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("111", "R1"))
    h = _auth_header(tokens)

    r = client.patch(
        "/vacancies/111", headers=h, params={"resume": "R1"},
        json={"notes": "хорошая компания", "fit_score": 7, "top10": "да", "relevance": "средняя"},
    )
    assert r.status_code == 200
    d = r.json()
    assert d["notes"] == "хорошая компания"
    assert d["fit_score"] == 7
    assert d["top10"] == "да"
    assert d["relevance"] == "средняя"


def test_vacancies_patch_not_found(client):
    tokens, uid = _register(client)
    r = client.patch("/vacancies/999", headers=_auth_header(tokens), params={"resume": "R1"}, json={"notes": "x"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------ отклики
def test_applications_list_empty(client):
    tokens, uid = _register(client)
    r = client.get("/applications", headers=_auth_header(tokens))
    assert r.status_code == 200
    assert r.json()["total"] == 0


def test_applications_list_and_patch(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_application(_application("111", "R1", статус="отправлен"))
    h = _auth_header(tokens)

    r = client.get("/applications", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["vacancy_id"] == "111"
    assert body["items"][0]["status"] == "отправлен"

    # вперёд: отправлен -> приглашение
    r = client.patch("/applications/111", headers=h, params={"resume": "R1"}, json={"status": "приглашение"})
    assert r.status_code == 200
    assert r.json()["status"] == "приглашение"

    # назад: приглашение -> отправлен (запрещено)
    r = client.patch("/applications/111", headers=h, params={"resume": "R1"}, json={"status": "отправлен"})
    assert r.status_code == 200
    assert r.json()["status"] == "приглашение"

    # примечания
    r = client.patch("/applications/111", headers=h, params={"resume": "R1"}, json={"notes": "HR написал"})
    assert r.json()["notes"] == "HR написал"


def test_applications_patch_not_found(client):
    tokens, uid = _register(client)
    r = client.patch("/applications/999", headers=_auth_header(tokens), params={"resume": "R1"}, json={"notes": "x"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------ research
def test_research_list(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.append_research_event({
        "source": "hh", "дата": "2026-12-02", "id": "111", "резюме": "R1",
        "компания": "Acme", "вакансия": "Senior Go Developer",
        "треб_общие": "Go; SQL", "треб_ключевые": "Kubernetes", "треб_нишевые": "eBPF",
        "вилка": "250000-350000", "формат": "remote", "релевантность": "высокая", "топ10": "да",
    })
    st.append_research_event({
        "source": "hh", "дата": "2026-12-03", "id": "222", "резюме": "R2",
        "компания": "Globex", "вакансия": "Backend Python",
        "треб_общие": "Python", "треб_ключевые": "FastAPI", "треб_нишевые": "",
        "вилка": "", "формат": "hybrid", "релевантность": "средняя", "топ10": "",
    })
    h = _auth_header(tokens)

    r = client.get("/research", headers=h)
    assert r.status_code == 200
    assert r.json()["total"] == 2

    r = client.get("/research", headers=h, params={"resume": "R1"})
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["vacancy_id"] == "111"
    assert body["items"][0]["req_key"] == "Kubernetes"


# ------------------------------------------------------------------ профиль
def test_profile_get_put(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)

    r = client.get("/profile", headers=h)
    assert r.status_code == 200
    assert r.json() == {"excluded_companies": [], "resume_hashes": {}}

    r = client.put("/profile", headers=h, json={
        "excluded_companies": [{"name": "BadCo", "reason": "токсичная среда"}],
        "resume_hashes": {"R1": "abc123"},
    })
    assert r.status_code == 200
    assert r.json()["excluded_companies"][0]["name"] == "BadCo"
    assert r.json()["resume_hashes"] == {"R1": "abc123"}

    r = client.get("/profile", headers=h)
    assert r.json()["resume_hashes"] == {"R1": "abc123"}


def test_profile_put_partial_preserves_other(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.save_profile([{"name": "Old"}], {"R1": "h1"})
    h = _auth_header(tokens)

    # меняем только excluded_companies, resume_hashes сохраняется
    r = client.put("/profile", headers=h, json={"excluded_companies": [{"name": "New"}]})
    assert r.status_code == 200
    assert r.json()["excluded_companies"] == [{"name": "New"}]
    assert r.json()["resume_hashes"] == {"R1": "h1"}


# ------------------------------------------------------------------ резюме
def test_resumes_list_empty(client):
    tokens, uid = _register(client)
    r = client.get("/resumes", headers=_auth_header(tokens))
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_resumes_upsert(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)

    r = client.put("/resumes/R1", headers=h, json={"role": "developer", "title": "Senior Go Dev"})
    assert r.status_code == 200
    assert r.json()["slot"] == "R1"
    assert r.json()["role"] == "developer"
    assert r.json()["title"] == "Senior Go Dev"

    # частичное обновление: title меняется, role сохраняется
    r = client.put("/resumes/R1", headers=h, json={"title": "Staff Go Dev"})
    assert r.json()["title"] == "Staff Go Dev"
    assert r.json()["role"] == "developer"

    r = client.get("/resumes", headers=h)
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["slot"] == "R1"
    assert items[0]["title"] == "Staff Go Dev"


def test_resumes_visibility(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)

    r = client.put("/resumes/R1", headers=h, json={"role": "developer", "visibility": "all"})
    assert r.status_code == 200
    assert r.json()["visibility"] == "all"
    assert r.json()["last_boosted_at"] is None

    # частичное обновление: visibility меняется, role сохраняется
    r = client.put("/resumes/R1", headers=h, json={"visibility": "hidden"})
    assert r.json()["visibility"] == "hidden"
    assert r.json()["role"] == "developer"

    r = client.get("/resumes", headers=h)
    items = r.json()["items"]
    assert items[0]["visibility"] == "hidden"
    assert items[0]["last_boosted_at"] is None


def test_resumes_history(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)

    # пусто
    r = client.get("/resumes/R1/history", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []

    # добавить две записи
    r = client.post("/resumes/R1/history", headers=h, json={
        "cycle": "2026-W51", "changed": "добавил Go",
        "hypothesis": "больше релевантных", "impact": "",
    })
    assert r.status_code == 200
    assert r.json()["slot"] == "R1"
    assert r.json()["changed"] == "добавил Go"

    r = client.post("/resumes/R1/history", headers=h, json={
        "cycle": "2026-W52", "changed": "добавил Kubernetes",
    })
    assert r.status_code == 200

    r = client.get("/resumes/R1/history", headers=h)
    items = r.json()["items"]
    assert len(items) == 2
    # новые сверху
    assert items[0]["changed"] == "добавил Kubernetes"
    assert items[1]["changed"] == "добавил Go"
    assert items[1]["hypothesis"] == "больше релевантных"


# ------------------------------------------------------------------ настройки
def test_settings_preferences(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)

    # дефолты
    r = client.get("/settings/preferences", headers=h)
    assert r.status_code == 200
    assert r.json() == {"salary_range": "", "triage_keywords": {}, "sources": {}}

    # полное обновление
    r = client.put("/settings/preferences", headers=h, json={
        "salary_range": "250-350", "triage_keywords": {"R1": ["go", "k8s"]},
        "sources": {"hh": True},
    })
    assert r.status_code == 200
    assert r.json()["salary_range"] == "250-350"
    assert r.json()["triage_keywords"] == {"R1": ["go", "k8s"]}
    assert r.json()["sources"] == {"hh": True}

    # частичное: меняем только salary_range, остальное сохраняется
    r = client.put("/settings/preferences", headers=h, json={"salary_range": "300-400"})
    assert r.json()["salary_range"] == "300-400"
    assert r.json()["triage_keywords"] == {"R1": ["go", "k8s"]}
    assert r.json()["sources"] == {"hh": True}

    r = client.get("/settings/preferences", headers=h)
    assert r.json()["salary_range"] == "300-400"


# ------------------------------------------------------------------ циклы
def test_cycles_empty(client):
    tokens, uid = _register(client)
    h = _auth_header(tokens)
    r = client.get("/cycles", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []
    r = client.get("/cycles/current", headers=h)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_cycles_list_and_current(client):
    tokens, uid = _register(client)
    with get_engine().begin() as conn:
        conn.execute(insert(cycles).values(
            user_id=uid, started_at=date(2026, 12, 1), ended_at=date(2026, 12, 7),
            summary="цикл 1", metrics={"invitations": 2},
        ))
    h = _auth_header(tokens)

    r = client.get("/cycles", headers=h)
    body = r.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["summary"] == "цикл 1"
    assert body["items"][0]["started_at"] == "2026-12-01"

    r = client.get("/cycles/current", headers=h)
    assert r.status_code == 200
    assert r.json()["metrics"] == {"invitations": 2}


# ------------------------------------------------------------------ дашборд
def test_dashboard_metrics(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    st.upsert_vacancy(_vacancy("1", "R1", исследовано="2026-12-02", топ10="да", статус="проанализирована"))
    st.upsert_vacancy(_vacancy("2", "R1", отклик="2026-12-03", статус="отклик"))
    st.upsert_vacancy(_vacancy("3", "R1", статус="рассматриваю"))
    st.upsert_application(_application("1", "R1", статус="приглашение"))
    st.upsert_application(_application("2", "R1", статус="отправлен"))
    st.upsert_application(_application("3", "R1", статус="отказ"))
    st.upsert_application(_application("4", "R1", статус="собеседование"))
    h = _auth_header(tokens)

    r = client.get("/dashboard", headers=h)
    assert r.status_code == 200
    v = r.json()["vacancies"]
    a = r.json()["applications"]
    assert v["total"] == 3
    assert v["researched"] == 1
    assert v["applied"] == 1
    assert v["top10"] == 1
    assert v["by_status"]["проанализирована"] == 1
    assert a["total"] == 4
    assert a["invitations"] == 2
    assert a["rejections"] == 1
    assert a["conversion"] == 0.5


def test_dashboard_by_source(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    # hh: 2 вакансии (1 исследовано + топ-10, 1 отклик), 2 отклика (приглашение + отказ)
    st.upsert_vacancy(_vacancy("b1", "R1", source="hh", исследовано="2026-12-02", топ10="да"))
    st.upsert_vacancy(_vacancy("b2", "R1", source="hh", отклик="2026-12-03", статус="отклик"))
    # habr: 1 вакансия (исследовано), 1 отклик (приглашение)
    st.upsert_vacancy(_vacancy("b3", "R1", source="habr", исследовано="2026-12-04"))
    st.upsert_application(_application("b1", "R1", source="hh", статус="приглашение"))
    st.upsert_application(_application("b2", "R1", source="hh", статус="отказ"))
    st.upsert_application(_application("b3", "R1", source="habr", статус="приглашение"))
    h = _auth_header(tokens)

    r = client.get("/dashboard", headers=h)
    assert r.status_code == 200
    v = r.json()["vacancies"]["by_source"]
    a = r.json()["applications"]["by_source"]
    assert v["hh"] == {"total": 2, "researched": 1, "applied": 1, "top10": 1}
    assert v["habr"] == {"total": 1, "researched": 1, "applied": 0, "top10": 0}
    assert a["hh"] == {"total": 2, "invitations": 1, "rejections": 1, "conversion": 0.5}
    assert a["habr"] == {"total": 1, "invitations": 1, "rejections": 0, "conversion": 1.0}


def test_dashboard_stats(client):
    tokens, uid = _register(client)
    st = _storage_for(uid)
    ref = date.today()
    ws = iso_week_start(ref)
    prev_ws = ws - timedelta(weeks=1)

    # текущая неделя: 2 отклика (приглашение + отправлен), 1 исследовано
    st.upsert_application(_application("s1", "R1", дата=ref.isoformat(), статус="приглашение"))
    st.upsert_application(_application("s2", "R1", дата=ref.isoformat(), статус="отправлен"))
    st.upsert_vacancy(_vacancy("s1", "R1", найдено=ref.isoformat(), исследовано=ref.isoformat()))
    # прошлая неделя: 1 отказ, 1 исследовано
    st.upsert_application(_application("s3", "R1", дата=prev_ws.isoformat(), статус="отказ"))
    st.upsert_vacancy(_vacancy("s3", "R1", найдено=prev_ws.isoformat(), исследовано=prev_ws.isoformat()))
    h = _auth_header(tokens)

    r = client.get("/dashboard/stats", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["window_weeks"] == 3
    assert len(body["weeks"]) == 3
    assert len(body["days"]) == 7
    cur = body["weeks"][0]
    prev = body["weeks"][1]
    assert cur["index"] == 0 and prev["index"] == 1
    assert cur["applications"] == 2
    assert cur["invitations"] == 1
    assert cur["rejections"] == 0
    assert cur["investigated"] == 1
    assert cur["no_response"] == 1
    assert prev["applications"] == 1
    assert prev["rejections"] == 1
    assert prev["investigated"] == 1
    assert body["total_applications"] == 3


# ------------------------------------------------------------------ изоляция
def test_isolation_two_users(client):
    tokens_a, uid_a = _register(client)
    tokens_b, uid_b = _register(client)
    assert uid_a != uid_b
    _storage_for(uid_a).upsert_vacancy(_vacancy("111", "R1"))

    r = client.get("/vacancies", headers=_auth_header(tokens_a))
    assert r.json()["total"] == 1

    r = client.get("/vacancies", headers=_auth_header(tokens_b))
    assert r.json()["total"] == 0

    # B не видит вакансию A даже по прямому id
    r = client.get("/vacancies/111", headers=_auth_header(tokens_b), params={"resume": "R1"})
    assert r.status_code == 404
