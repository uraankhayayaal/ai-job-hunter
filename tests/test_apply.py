"""Тесты Task 3 (Apply endpoint + guard_check).

Unit: perform_apply (guard -> source.apply -> record) — applied, blocked
(excluded / cooldown), not_found, bad_resume, captcha, source_error,
unsupported, apply_failed. Источник — FakeSource (без CDP).
API: POST /vacancies/{id}/apply — auth, applied (сериализация), not_found,
blocked (details.guard), captcha (424), изоляция по user_id.
Требуют Postgres; пропускаются, если БД недоступна.
"""
from __future__ import annotations

import itertools
import os
import random
import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.apply_service import perform_apply
from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
from core.sources.base import CaptchaError, SourceError, SourceNotSupported
from core.sql_schema import core_metadata
from core.storage.sql import SqlStorage


# ------------------------------------------------------------------ helpers
def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


_UID = itertools.count(random.randint(1_000_000, 9_999_999))


def _uid() -> int:
    return next(_UID)


def _settings(**kw) -> Settings:
    base = dict(env="test", browser_cdp_url="http://cdp.test")
    base.update(kw)
    return Settings(**base)


class _WS:
    """Минимальный stub Workspace: SqlStorage использует только ws.user_id."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


def _storage(engine: Engine, uid: int) -> SqlStorage:
    return SqlStorage(_WS(uid), engine=engine)


def fast_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {"total": 1})
    return {"ok": True}


def _register(client: TestClient, password: str = "secret-pass-123") -> tuple[dict, int]:
    email = f"user_{uuid.uuid4().hex[:12]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    tokens = r.json()
    me = client.get("/auth/me", headers=_auth(tokens))
    assert me.status_code == 200, me.text
    return tokens, me.json()["id"]


def _auth(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _app_with(engine: Engine, cycle_fn: Callable):
    runner = JobRunner(engine, cycle_fn=cycle_fn)
    return create_app(runner=runner), runner


def _cfg() -> dict:
    return {"applications": {"reapply_cooldown_days": 30}}


def _seed_vacancy(
    st: SqlStorage,
    vid: str = "123",
    resume: str = "R1",
    company: str = "Acme",
    title: str = "Backend Go",
) -> None:
    st.upsert_vacancy({
        "source": "hh",
        "id": vid,
        "резюме": resume,
        "компания": company,
        "вакансия": title,
        "статус": "рассматриваю",
    })


class FakeSource:
    """Фейковый источник: apply возвращает заданный dict или бросает исключение."""

    def __init__(self, result: dict | None = None, exc: Exception | None = None) -> None:
        self._result = result if result is not None else {"ok": True}
        self._exc = exc
        self.calls: list[tuple] = []

    def apply(self, vacancy_id: str, resume_slot: str, letter: str = "", **kw) -> dict:
        self.calls.append((vacancy_id, resume_slot, letter))
        if self._exc is not None:
            raise self._exc
        return self._result


def _patch_apply(monkeypatch: pytest.MonkeyPatch, source: FakeSource) -> None:
    monkeypatch.setattr(
        "backend.app.routers.vacancies.build_source",
        lambda storage, settings, config=None, name="hh": source,
    )
    monkeypatch.setattr(
        "backend.app.routers.vacancies.load_process_config",
        lambda: _cfg(),
    )


# ------------------------------------------------------------------ фикстуры
@pytest.fixture
def pg_engine() -> Iterator[Engine]:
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
    yield engine
    engine.dispose()


# ============================================================ perform_apply
def test_perform_apply_applied(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "123", "R1", letter="привет", hypothesis="h", customization="c")
    assert r["status"] == "applied"
    assert r["application"]["вакансия_id"] == "123"
    assert r["application"]["резюме"] == "R1"
    assert r["application"]["статус"] == "отправлен"
    assert r["application"]["гипотеза"] == "h"
    assert r["vacancy"]["статус"] == "отклик"
    assert src.calls == [("123", "R1", "привет")]
    # записано в БД
    assert any(a["вакансия_id"] == "123" for a in st.load_applications("R1"))
    assert st.find_vacancy("123", "R1")["статус"] == "отклик"


def test_perform_apply_blocked_excluded(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.save_profile(excluded=[{"name": "BadCo", "reason": "bad"}], hashes={})
    _seed_vacancy(st, company="BadCo")
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "blocked"
    assert "excluded_company" in r["guard"]["summary"]["blocked_by"]
    assert src.calls == []  # apply не вызывался


def test_perform_apply_blocked_cooldown(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    # предыдущий отклик вчера -> кулдаун 30 дней
    st.upsert_application({
        "вакансия_id": "123",
        "резюме": "R1",
        "дата": (date.today() - timedelta(days=1)).isoformat(),
        "компания": "Acme",
        "вакансия": "Backend Go",
        "статус": "отправлен",
    })
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "blocked"
    assert "cooldown" in r["guard"]["summary"]["blocked_by"]
    assert src.calls == []


def test_perform_apply_not_found(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "999", "R1")
    assert r["status"] == "not_found"
    assert src.calls == []


def test_perform_apply_bad_resume(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "123", "R3")
    assert r["status"] == "error"
    assert "R1 or R2" in r["error"]
    assert src.calls == []


def test_perform_apply_captcha_dict(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource(result={"ok": False, "captcha": True, "stage": "apply"})
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "needs_captcha"


def test_perform_apply_captcha_exc(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource(exc=CaptchaError("капча"))
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "needs_captcha"


def test_perform_apply_source_error(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource(exc=SourceError("cdp down"))
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "error"
    assert "cdp down" in r["error"]


def test_perform_apply_unsupported(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource(exc=SourceNotSupported("apply не поддерживается"))
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "unsupported"
    assert "не поддерживается" in r["error"]


def test_perform_apply_apply_failed(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)
    src = FakeSource(result={"ok": False, "error": "boom"})
    r = perform_apply(st, src, _cfg(), "123", "R1")
    assert r["status"] == "error"
    assert "boom" in r["error"]


def test_perform_apply_habr_source(pg_engine: Engine) -> None:
    """source_name=habr: строка habr находится, отклик записан с source=habr."""
    st = _storage(pg_engine, _uid())
    st.upsert_vacancy({
        "source": "habr", "id": "555", "резюме": "R1",
        "компания": "CodeScout", "вакансия": "Python Dev",
        "статус": "рассматриваю",
    })
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "555", "R1", source_name="habr")
    assert r["status"] == "applied"
    assert r["application"]["source"] == "habr"
    assert r["vacancy"]["source"] == "habr"
    apps = st.load_applications("R1")
    assert len(apps) == 1
    assert apps[0]["source"] == "habr"
    assert st.find_vacancy("555", "R1", "habr")["статус"] == "отклик"


def test_perform_apply_habr_not_found_in_hh(pg_engine: Engine) -> None:
    """Вакансия есть только в hh -> source_name=habr не найдёт её."""
    st = _storage(pg_engine, _uid())
    _seed_vacancy(st)  # source=hh
    src = FakeSource()
    r = perform_apply(st, src, _cfg(), "123", "R1", source_name="habr")
    assert r["status"] == "not_found"
    assert src.calls == []


def test_perform_apply_manual_skips_source(pg_engine: Engine) -> None:
    """manual=True: source.apply не вызывается, guard + фиксация работают."""
    st = _storage(pg_engine, _uid())
    st.upsert_vacancy({
        "source": "habr", "id": "555", "резюме": "R1",
        "компания": "CodeScout", "вакансия": "Python Dev",
    })
    src = FakeSource(exc=SourceNotSupported("apply не поддерживается"))
    r = perform_apply(st, src, _cfg(), "555", "R1", source_name="habr", manual=True)
    assert r["status"] == "applied"
    assert src.calls == []  # apply не вызывался
    assert r["application"]["статус"] == "отправлен"


def test_perform_apply_source_isolation_cooldown(pg_engine: Engine) -> None:
    """Отклик в hh на id 123 не блокирует отклик в habr на тот же id."""
    st = _storage(pg_engine, _uid())
    st.upsert_vacancy({
        "source": "hh", "id": "123", "резюме": "R1",
        "компания": "Acme", "вакансия": "Backend Go",
    })
    st.upsert_vacancy({
        "source": "habr", "id": "123", "резюме": "R1",
        "компания": "HabrCo", "вакансия": "Go Dev",
    })
    st.upsert_application({
        "source": "hh", "вакансия_id": "123", "резюме": "R1",
        "дата": (date.today() - timedelta(days=1)).isoformat(),
        "компания": "Acme", "вакансия": "Backend Go", "статус": "отправлен",
    })
    src = FakeSource()
    # hh — кулдаун
    r_hh = perform_apply(st, src, _cfg(), "123", "R1")
    assert r_hh["status"] == "blocked"
    assert "cooldown" in r_hh["guard"]["summary"]["blocked_by"]
    # habr — тот же id, другой источник: отклик прошёл
    r_habr = perform_apply(st, src, _cfg(), "123", "R1", source_name="habr")
    assert r_habr["status"] == "applied"
    assert r_habr["application"]["source"] == "habr"


# ================================================================ API apply
def test_api_apply_requires_auth(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        assert client.post("/vacancies/123/apply", json={"resume": "R1"}).status_code == 401


def test_api_apply_applied(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_apply(monkeypatch, FakeSource())
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_vacancy({
            "source": "hh", "id": "123", "резюме": "R1",
            "компания": "Acme", "вакансия": "Backend Go",
        })
        r = client.post("/vacancies/123/apply", json={"resume": "R1", "letter": "привет"}, headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "applied"
        assert body["application"]["vacancy_id"] == "123"
        assert body["application"]["resume_slot"] == "R1"
        assert body["application"]["status"] == "отправлен"
        assert body["vacancy"]["id"] == "123"
        assert body["vacancy"]["status"] == "отклик"


def test_api_apply_not_found(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_apply(monkeypatch, FakeSource())
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.post("/vacancies/999/apply", json={"resume": "R1"}, headers=h)
        assert r.status_code == 404


def test_api_apply_blocked(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_apply(monkeypatch, FakeSource())
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        st = _storage(pg_engine, uid)
        st.save_profile(excluded=[{"name": "BadCo", "reason": "bad"}], hashes={})
        st.upsert_vacancy({
            "source": "hh", "id": "123", "резюме": "R1",
            "компания": "BadCo", "вакансия": "Backend Go",
        })
        r = client.post("/vacancies/123/apply", json={"resume": "R1"}, headers=h)
        assert r.status_code == 409
        body = r.json()
        assert body["error"]["code"] == "guard_blocked"
        assert "excluded_company" in body["error"]["details"]["summary"]["blocked_by"]


def test_api_apply_captcha(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_apply(monkeypatch, FakeSource(result={"ok": False, "captcha": True}))
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_vacancy({
            "source": "hh", "id": "123", "резюме": "R1",
            "компания": "Acme", "вакансия": "Backend Go",
        })
        r = client.post("/vacancies/123/apply", json={"resume": "R1"}, headers=h)
        assert r.status_code == 424
        assert r.json()["error"]["code"] == "needs_captcha"


def test_api_apply_manual_habr(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """manual=true + ?source=habr: source.apply не вызывается, записано в БД."""
    src = FakeSource(exc=SourceNotSupported("apply не поддерживается"))
    _patch_apply(monkeypatch, src)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_vacancy({
            "source": "habr", "id": "555", "резюме": "R1",
            "компания": "CodeScout", "вакансия": "Python Dev",
        })
        r = client.post(
            "/vacancies/555/apply?source=habr",
            json={"resume": "R1", "manual": True},
            headers=h,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "applied"
        assert body["vacancy"]["source"] == "habr"
        assert src.calls == []  # ручной режим: CDP не трогали


def test_api_apply_isolation(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_apply(monkeypatch, FakeSource())
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens_a, uid_a = _register(client)
        tokens_b, _ = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)
        _storage(pg_engine, uid_a).upsert_vacancy({
            "source": "hh", "id": "123", "резюме": "R1",
            "компания": "Acme", "вакансия": "Backend Go",
        })
        # у A — отклик прошёл
        assert client.post("/vacancies/123/apply", json={"resume": "R1"}, headers=h_a).status_code == 200
        # у B вакансии нет -> 404 (изоляция по user_id)
        assert client.post("/vacancies/123/apply", json={"resume": "R1"}, headers=h_b).status_code == 404
