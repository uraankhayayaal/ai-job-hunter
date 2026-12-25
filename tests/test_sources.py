"""Тесты источников: контракт JobSource (mock source), ManualSource, фабрика
get_source, HHSource (search NAPI/seed, fetch_details SSR, resume_*, CDP-ошибки)
через httpx.MockTransport — без сети и браузера.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from core.sources import (
    DEFAULT_SOURCE,
    DETAIL_FIELDS,
    SEARCH_FIELDS,
    GetMatchSource,
    HabrSource,
    HHSource,
    JobSource,
    ManualSource,
    SourceError,
    SourceNotSupported,
    get_source,
)
from core.sources.base import ReloginRequiredError
from core.sources.hh import (
    JS_CAPTCHA,
    JS_CLICK_APPLY,
    JS_LOGIN_STATE,
    JS_WAIT_APPLY_BTN,
)

CFG = {
    "triage": {"keywords": {"R1": {"strong": ["ai", "llm"], "medium": ["python"]}}},
    "fetch": {"timeout": 5, "delay_min": 0.0, "delay_max": 0.0, "batch_limit": 10},
}

RESUMES = {
    "R1": {"text": "Python, AI-агенты", "title": "Backend / AI Engineer", "hash": "h1"},
    "R2": {"text": "PHP, Laravel", "title": "Backend Engineer (PHP)", "hash": "h2"},
}

NO_SLEEP = lambda s: None  # noqa: E731


class MockSource(JobSource):
    """Mock-источник для контрактных тестов."""

    name = "mock"

    def __init__(self) -> None:
        self.calls: list[str] = []

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": True,
            "fetch_details": True,
            "apply": False,
            "sync_statuses": False,
            "boost": False,
            "chats": False,
            "resume": False,
        }

    def search(self, resume_slot, page=0, per_page=50, **kw):
        self.calls.append(f"search:{resume_slot}:{page}")
        items = [
            {"id": "1", "source": "mock", "company": "A", "title": "t1", "url": "u1", "salary": "s1"},
            {"id": "2", "source": "mock", "company": "B", "title": "t2", "url": "u2", "salary": "s2"},
        ]
        return items[page * per_page : (page + 1) * per_page]

    def fetch_details(self, ids):
        self.calls.append(f"fetch:{','.join(ids)}")
        return [
            {
                "id": i, "source": "mock", "company": "A", "title": "t", "url": "u",
                "salary": "s", "loc": "m", "cond": "c", "remote": "r",
                "req": "q", "resp": "p", "offer": "o", "skills": "k",
            }
            for i in ids
        ]


class BareSource(JobSource):
    """Минимальный подкласс: только абстрактные методы, опциональные — по умолчанию."""

    name = "bare"

    @property
    def capabilities(self) -> dict[str, bool]:
        return {"search": True, "fetch_details": True}

    def search(self, resume_slot, page=0, per_page=50, **kw):
        return []

    def fetch_details(self, ids):
        return []


# --- контракт JobSource -------------------------------------------------------

def test_contract_search_schema():
    src = MockSource()
    items = src.search("R1")
    assert items
    for it in items:
        for f in SEARCH_FIELDS:
            assert f in it, f"search item без поля {f}"
        assert it["source"] == "mock"


def test_contract_details_schema():
    src = MockSource()
    details = src.fetch_details(["1", "2"])
    assert [d["id"] for d in details] == ["1", "2"]
    for d in details:
        for f in DETAIL_FIELDS:
            assert f in d, f"detail без поля {f}"
        assert d["source"] == "mock"


def test_contract_capabilities_have_common_keys():
    sources = (
        MockSource(),
        HHSource(config=CFG, sleep_fn=NO_SLEEP),
        HabrSource(config=CFG, sleep_fn=NO_SLEEP),
        ManualSource(),
    )
    for src in sources:
        caps = src.capabilities
        for key in ("search", "fetch_details", "apply", "sync_statuses",
                    "boost", "chats", "resume"):
            assert key in caps
            assert isinstance(caps[key], bool)


def test_contract_optional_methods_default_not_supported():
    src = BareSource()
    with pytest.raises(SourceNotSupported):
        src.apply("1", "R1")
    with pytest.raises(SourceNotSupported):
        src.sync_statuses()
    with pytest.raises(SourceNotSupported):
        src.boost(["R1"])
    with pytest.raises(SourceNotSupported):
        src.chats(["1"])
    with pytest.raises(SourceNotSupported):
        src.resume_text("R1")
    with pytest.raises(SourceNotSupported):
        src.resume_title("R1")
    with pytest.raises(SourceNotSupported):
        src.resume_hash("R1")


# --- ManualSource --------------------------------------------------------------

def test_manual_capabilities_all_false():
    caps = ManualSource().capabilities
    assert all(v is False for v in caps.values())


def test_manual_search_raises():
    with pytest.raises(SourceNotSupported):
        ManualSource().search("R1")


def test_manual_fetch_raises():
    with pytest.raises(SourceNotSupported):
        ManualSource().fetch_details(["1"])


# --- фабрика get_source ---------------------------------------------------------

def test_factory_hh():
    assert isinstance(get_source("hh", config=CFG, sleep_fn=NO_SLEEP), HHSource)


def test_factory_default_name():
    assert isinstance(get_source(DEFAULT_SOURCE), HHSource)


def test_factory_manual():
    assert isinstance(get_source("manual"), ManualSource)


def test_factory_unknown():
    with pytest.raises(SourceError):
        get_source("linkedin")


# --- HHSource: search ------------------------------------------------------------

def make_napi_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/vacancies":
            return httpx.Response(200, json={
                "found": 2,
                "items": [
                    {
                        "id": "111",
                        "name": "AI Engineer",
                        "employer": {"name": "ACME"},
                        "alternate_url": "https://hh.ru/vacancy/111",
                        "salary": {"from": 200000, "to": 300000, "currency": "RUB"},
                    },
                    {"id": "222", "name": "Go Dev", "employer": {"name": "BCME"}},
                ],
            })
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_hh_search_napi():
    src = HHSource(config=CFG, transport=make_napi_transport(), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert [i["id"] for i in items] == ["111", "222"]
    assert items[0]["source"] == "hh"
    assert items[0]["company"] == "ACME"
    assert items[0]["title"] == "AI Engineer"
    assert items[0]["url"] == "https://hh.ru/vacancy/111"
    assert items[0]["salary"] == "200000–300000 ₽"
    assert items[1]["salary"] == "не указана"


def test_hh_search_napi_keywords_param():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["params"] = dict(request.url.params)
        return httpx.Response(200, json={"items": []})

    src = HHSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    src.search("R1")
    assert captured["params"]["keywords"] == "ai llm python"
    assert captured["params"]["order"] == "DATEDESC"


def test_hh_search_napi_forbidden_fallback_seed(tmp_path):
    (tmp_path / "r1_p1.json").write_text(
        json.dumps({"items": [{"id": "333", "title": "Senior AI", "company": "CCME"}]}),
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"errors": [{"type": "forbidden"}]})

    src = HHSource(
        config=CFG,
        transport=httpx.MockTransport(handler),
        search_dir=tmp_path,
        sleep_fn=NO_SLEEP,
    )
    items = src.search("R1")
    assert [i["id"] for i in items] == ["333"]
    assert items[0]["url"] == "https://hh.ru/vacancy/333"
    assert items[0]["salary"] == "не указана"
    assert items[0]["company"] == "CCME"


def test_hh_search_seed_pagination_dedup(tmp_path):
    (tmp_path / "r1_p1.json").write_text(
        json.dumps({"items": [{"id": "1"}, {"id": "2"}]}), encoding="utf-8")
    (tmp_path / "r1_p2.json").write_text(
        json.dumps({"items": [{"id": "2"}, {"id": "3"}]}), encoding="utf-8")
    (tmp_path / "r2_p1.json").write_text(
        json.dumps({"items": [{"id": "999"}]}), encoding="utf-8")
    src = HHSource(config=CFG, search_dir=tmp_path, sleep_fn=NO_SLEEP)
    items = src.search("R1", backend="seed")
    assert [i["id"] for i in items] == ["1", "2", "3"]
    assert src.search("R1", page=1, per_page=2, backend="seed")[0]["id"] == "3"


def test_hh_search_unknown_backend():
    src = HHSource(config=CFG, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.search("R1", backend="bogus")


def test_hh_search_no_keywords():
    src = HHSource(config={}, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.search("R1", backend="napi")


# --- HHSource: fetch_details -----------------------------------------------------

SSR_HTML = """<html><head><title>Вакансия</title></head><body>
<h1>Senior AI Engineer (LLM / AI Agents)</h1>
<div>200 000 – 300 000 ₽</div>
<div>Сейчас эту вакансию смотрят 12 человек</div>
<div>Оформление: Трудовой договор</div>
<div>График: Полный рабочий день</div>
<div>Откликнуться</div>
<div>ACME Corp</div>
<h2>Наши пожелания к кандидатам</h2>
<ul>
<li>Python 5+ лет</li>
<li>LLM, RAG, AI-агенты</li>
<li>Go — плюс</li>
<li>PostgreSQL</li>
<li>Kafka</li>
</ul>
<h2>Чем предстоит заниматься</h2>
<ul>
<li>Разработкой AI-агентов</li>
<li>Поддержкой LLM-платформы</li>
</ul>
<h2>Что мы предлагаем</h2>
<ul>
<li>Удалённо</li>
<li>ДМС</li>
</ul>
<h2>Ключевые навыки</h2>
<ul>
<li>Python</li>
<li>Go</li>
<li>FastAPI</li>
</ul>
<h2>Где предстоит работать</h2>
<div>Москва</div>
<div>Вакансия опубликована 1 января 2026</div>
</body></html>"""


def make_details_transport(status_by_id: dict[str, int] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        vid = request.url.path.rsplit("/", 1)[-1]
        status = (status_by_id or {}).get(vid, 200)
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, text=SSR_HTML)

    return httpx.MockTransport(handler)


def test_hh_fetch_details_ssr():
    src = HHSource(config=CFG, transport=make_details_transport(), sleep_fn=NO_SLEEP)
    details = src.fetch_details(["140981043"])
    assert len(details) == 1
    d = details[0]
    assert d["id"] == "140981043"
    assert d["source"] == "hh"
    assert d["url"] == "https://hh.ru/vacancy/140981043"
    assert d["title"] == "Senior AI Engineer (LLM / AI Agents)"
    assert d["salary"] == "200 000 – 300 000 ₽"
    assert d["company"] == "ACME Corp"
    assert d["remote"] is True
    assert "Python" in d["skills"]
    assert "AI-агентов" in d["resp"]
    assert "Москва" in d["loc"]
    assert d["viewers"] == "Сейчас эту вакансию смотрят 12 человек"
    for f in DETAIL_FIELDS:
        assert f in d


def test_hh_fetch_details_404_skipped():
    src = HHSource(
        config=CFG,
        transport=make_details_transport({"140981043": 404}),
        sleep_fn=NO_SLEEP,
    )
    assert src.fetch_details(["140981043"]) == []


def test_hh_fetch_details_captcha():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>Подтвердите, что вы не робот</body></html>")

    src = HHSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError, match="капча"):
        src.fetch_details(["140981043"])


def test_hh_fetch_details_retry_on_503():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, text=SSR_HTML)

    src = HHSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    details = src.fetch_details(["140981043"])
    assert len(details) == 1
    assert state["n"] == 2


def test_hh_fetch_details_batch_limit():
    src = HHSource(config=CFG, transport=make_details_transport(), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.fetch_details([str(i) for i in range(11)])


def test_hh_fetch_details_empty():
    src = HHSource(config=CFG, sleep_fn=NO_SLEEP)
    assert src.fetch_details([]) == []


# --- HHSource: resume_* -----------------------------------------------------------

def test_hh_resume_mapping():
    src = HHSource(config=CFG, resumes=RESUMES, sleep_fn=NO_SLEEP)
    assert src.resume_text("R1") == "Python, AI-агенты"
    assert src.resume_title("r1") == "Backend / AI Engineer"
    assert src.resume_hash("R2") == "h2"
    assert src.capabilities["resume"] is True


def test_hh_resume_missing_slot():
    src = HHSource(config=CFG, resumes=RESUMES, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceNotSupported):
        src.resume_text("R3")
    assert src.capabilities["resume"] is True


def test_hh_resume_no_mapping():
    src = HHSource(config=CFG, sleep_fn=NO_SLEEP)
    assert src.capabilities["resume"] is False
    with pytest.raises(SourceNotSupported):
        src.resume_title("R1")


# --- HHSource: CDP (без браузера — ошибка подключения) ----------------------------

def test_hh_cdp_apply_no_browser():
    src = HHSource(
        config=CFG, resumes=RESUMES, cdp_url="http://127.0.0.1:1", sleep_fn=NO_SLEEP
    )
    with pytest.raises(SourceError, match="CDP"):
        src.apply("140981043", "R1", letter="привет")


def test_hh_cdp_sync_statuses_no_browser():
    src = HHSource(config=CFG, cdp_url="http://127.0.0.1:1", sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError, match="CDP"):
        src.sync_statuses()


def test_hh_cdp_boost_no_browser():
    src = HHSource(
        config=CFG, resumes=RESUMES, cdp_url="http://127.0.0.1:1", sleep_fn=NO_SLEEP
    )
    with pytest.raises(SourceError, match="CDP"):
        src.boost(["R1"])


def test_hh_cdp_chats_no_browser():
    src = HHSource(config=CFG, cdp_url="http://127.0.0.1:1", sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError, match="CDP"):
        src.chats(["1"])


def test_hh_boost_no_hashes():
    src = HHSource(config=CFG, cdp_url="http://127.0.0.1:1", sleep_fn=NO_SLEEP)
    with pytest.raises(SourceNotSupported):
        src.boost(["R1"])


def test_hh_chats_empty_ids():
    src = HHSource(config=CFG, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.chats([])


def test_hh_apply_empty_id():
    src = HHSource(config=CFG, resumes=RESUMES, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.apply("", "R1")


# --- HHSource: check_session + ReloginRequiredError (fake page) -------------------

class _FakePage:
    """Фейковая Playwright-страница: goto + evaluate по точным JS-сниппетам."""

    def __init__(self, login_state: dict | None = None, eval_map: dict | None = None) -> None:
        self._login_state = login_state or {"login": False, "url": "", "captcha": False}
        self._eval_map = dict(eval_map or {})
        self.url = "about:blank"
        self.gone_to: list[str] = []

    async def goto(self, url: str, **kw) -> None:
        self.gone_to.append(url)
        self.url = url

    async def wait_for_function(self, fn, **kw):
        return None

    async def wait_for_timeout(self, ms) -> None:
        return None

    async def evaluate(self, js, *args):
        if js == JS_LOGIN_STATE:
            return self._login_state
        if js in self._eval_map:
            return self._eval_map[js]
        return None


def _hh_with_page(login_state: dict, eval_map: dict | None = None) -> tuple[HHSource, _FakePage]:
    src = HHSource(config=CFG, resumes=RESUMES, sleep_fn=NO_SLEEP)
    page = _FakePage(login_state=login_state, eval_map=eval_map)
    src._cdp_page = lambda action: asyncio.run(action(page))
    return src, page


def test_hh_check_session_logged_in():
    src, page = _hh_with_page(
        {"login": False, "url": "https://hh.ru/applicant/negotiations", "captcha": False}
    )
    result = src.check_session()
    assert result["logged_in"] is True
    assert result["captcha"] is False
    assert result["source"] == "hh"
    assert page.gone_to == ["https://hh.ru/applicant/negotiations"]


def test_hh_check_session_expired():
    src, _ = _hh_with_page(
        {"login": True, "url": "https://passport.hh.ru/login", "captcha": False}
    )
    result = src.check_session()
    assert result["logged_in"] is False
    assert result["url"] == "https://passport.hh.ru/login"
    assert result["captcha"] is False


def test_hh_check_session_captcha_not_blocking():
    src, _ = _hh_with_page(
        {"login": False, "url": "https://hh.ru/applicant/negotiations", "captcha": True}
    )
    result = src.check_session()
    assert result["logged_in"] is True  # капча не блокирует пробник
    assert result["captcha"] is True


def test_hh_apply_relogin_required():
    src, _ = _hh_with_page(
        {"login": True, "url": "https://passport.hh.ru/login", "captcha": False},
        eval_map={JS_CAPTCHA: False, JS_WAIT_APPLY_BTN: True, JS_CLICK_APPLY: True},
    )
    with pytest.raises(ReloginRequiredError):
        src.apply("140981043", "R1", letter="привет")


def test_hh_boost_relogin_required():
    src, _ = _hh_with_page({"login": True, "url": "https://passport.hh.ru/login"})
    with pytest.raises(ReloginRequiredError):
        src.boost(["R1"])


def test_hh_sync_statuses_relogin_required():
    src, _ = _hh_with_page({"login": True, "url": "https://passport.hh.ru/login"})
    with pytest.raises(ReloginRequiredError):
        src.sync_statuses()


def test_hh_chats_relogin_required():
    src, _ = _hh_with_page({"login": True, "url": "https://passport.hh.ru/login"})
    with pytest.raises(ReloginRequiredError):
        src.chats(["1"])


# --- HabrSource -------------------------------------------------------------------

HABR_SEARCH_HTML = """<html><body>
<div class="vacancies-header">Найдено 2 вакансии</div>
<div class="vacancy-card vacancy-card--bp"><div class="backdrop"></div>
<div class="vacancy-card__content"><div class="vacancy-card__header">
<a class="link-comp" href="/vacancies/1000000001"><span class="vacancy-card__title-link">Go Developer</span></a>
</div><div class="vacancy-card__company">
<a class="link-comp" href="/companies/acme">ACME</a>
</div><div class="basic-salary">от 250 000 до 270 000 ₽</div>
<div class="vacancy-card__meta"><div class="vacancy-meta">
<div class="basic-chip chip-with-icon"><span class="chip-with-icon__text">Lead</span></div>
</div></div></div></div>
<div class="vacancy-card"><div class="backdrop"></div>
<div class="vacancy-card__content"><div class="vacancy-card__header">
<a class="link-comp" href="/vacancies/1000000002"><span class="vacancy-card__title-link">Python Intern</span></a>
</div><div class="vacancy-card__company">
<a class="link-comp" href="/companies/bcme">BCME</a>
</div><div class="vacancy-card__meta"><div class="vacancy-meta">
<div class="basic-chip chip-with-icon"><span class="chip-with-icon__text">Intern</span></div>
<div class="basic-chip chip-without-icon"><span class="chip-without-icon__text">Москва</span></div>
</div></div></div></div>
</body></html>"""

HABR_DETAIL_HTML = """<html><body>
<h1>Go Developer (Senior)</h1>
<div class="vacancy-header__salary"><div class="basic-salary">от 250 000 до 270 000 ₽</div></div>
<div class="vacancy-company__title"><a class="link-comp" href="/companies/acme">ACME</a></div>
<div class="content-section"><h2 class="content-section__title">Требования</h2>
<div class="basic-chip chip-with-icon"><span class="chip-with-icon__text">Бэкенд-разработчик</span></div>
<div class="basic-chip chip-with-icon"><span class="chip-with-icon__text">Lead</span></div>
<div class="basic-chip chip-without-icon"><span class="chip-without-icon__text">Go</span></div>
<div class="basic-chip chip-without-icon"><span class="chip-without-icon__text">PostgreSQL</span></div>
</div>
<div class="content-section"><h2 class="content-section__title">Условия</h2>
<div class="basic-chip chip-with-icon"><span class="chip-with-icon__text">Можно удалённо</span></div>
</div>
<div class="content-section"><h2 class="content-section__title">Компания</h2>
<p>ACME — компания.</p>
</div>
<div class="vacancy-description"><div class="vacancy-description__text">
<div class="style-ugc"><div class="habr-wysiwyg-content">
<p>Чем предстоит заниматься:</p><p>Разработка сервисов на Go.</p>
<p>Требования:</p><p>Go 3+ года.</p>
</div></div></div></div>
</body></html>"""


def make_habr_transport(status_by_id: dict[str, int] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/vacancies" and "q" in request.url.params:
            return httpx.Response(200, text=HABR_SEARCH_HTML)
        vid = request.url.path.rsplit("/", 1)[-1]
        status = (status_by_id or {}).get(vid, 200)
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, text=HABR_DETAIL_HTML)

    return httpx.MockTransport(handler)


def test_factory_habr():
    assert isinstance(get_source("habr", config=CFG, sleep_fn=NO_SLEEP), HabrSource)


def test_habr_search():
    src = HabrSource(config=CFG, transport=make_habr_transport(), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert [i["id"] for i in items] == ["1000000001", "1000000002"]
    for it in items:
        for f in SEARCH_FIELDS:
            assert f in it
        assert it["source"] == "habr"
    assert items[0]["title"] == "Go Developer"
    assert items[0]["company"] == "ACME"
    assert items[0]["salary"] == "от 250 000 до 270 000 ₽"
    assert items[0]["url"] == "https://career.habr.com/vacancies/1000000001"
    assert items[1]["salary"] == "не указана"


def test_habr_search_params():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["params"] = dict(request.url.params)
        return httpx.Response(200, text=HABR_SEARCH_HTML)

    src = HabrSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    src.search("R1")
    assert captured["params"]["q"] == "ai llm python"
    assert captured["params"]["type"] == "all"
    assert captured["params"]["page"] == "1"
    src.search("R1", page=2)
    assert captured["params"]["page"] == "3"


def test_habr_search_no_keywords():
    src = HabrSource(config={}, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.search("R1")


def test_habr_fetch_details():
    src = HabrSource(config=CFG, transport=make_habr_transport(), sleep_fn=NO_SLEEP)
    details = src.fetch_details(["1000000001"])
    assert len(details) == 1
    d = details[0]
    for f in DETAIL_FIELDS:
        assert f in d, f"detail без поля {f}"
    assert d["id"] == "1000000001"
    assert d["source"] == "habr"
    assert d["title"] == "Go Developer (Senior)"
    assert d["company"] == "ACME"
    assert d["salary"] == "от 250 000 до 270 000 ₽"
    assert d["remote"] is True
    assert d["cond"] == "Можно удалённо"
    assert d["offer"] == "Можно удалённо"
    assert d["skills"] == "Бэкенд-разработчик; Lead; Go; PostgreSQL"
    assert "Разработка сервисов на Go." in d["req"]
    assert "<" not in d["req"]
    assert d["url"] == "https://career.habr.com/vacancies/1000000001"


def test_habr_fetch_details_404_skipped():
    src = HabrSource(
        config=CFG,
        transport=make_habr_transport({"1000000001": 404}),
        sleep_fn=NO_SLEEP,
    )
    assert src.fetch_details(["1000000001"]) == []


def test_habr_fetch_details_captcha():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>Подтвердите, что вы не робот</body></html>")

    src = HabrSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError, match="капча"):
        src.fetch_details(["1000000001"])


def test_habr_fetch_details_retry_on_503():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, text=HABR_DETAIL_HTML)

    src = HabrSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    details = src.fetch_details(["1000000001"])
    assert len(details) == 1
    assert state["n"] == 2


def test_habr_fetch_details_batch_limit():
    src = HabrSource(config=CFG, transport=make_habr_transport(), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.fetch_details([str(i) for i in range(11)])


def test_habr_fetch_details_empty():
    src = HabrSource(config=CFG, sleep_fn=NO_SLEEP)
    assert src.fetch_details([]) == []


def test_habr_apply_not_supported():
    src = HabrSource(config=CFG, transport=make_habr_transport(), sleep_fn=NO_SLEEP)
    assert src.capabilities["apply"] is False
    with pytest.raises(SourceNotSupported):
        src.apply("1000000001", "R1", letter="привет")


# --- GetMatchSource -----------------------------------------------------------------

GM_OFFERS = [
    {
        "id": 1001, "position": "Go Developer",
        "url": "/vacancies/1001-go-developer",
        "company": {"name": "ACME"}, "incognito_publication": False,
        "salary_description": "от 250 000 до 300 000 ₽/мес", "salary_hidden": False,
        "offer_description": "<p>Разработка сервисов на Go и Python.</p>",
        "skills_objects": [
            {"name": "Go", "slug": "go", "is_custom": False},
            {"name": "PostgreSQL", "slug": "postgresql", "is_custom": False},
        ],
        "location_items": [{"label": "Москва", "format": "remote"}],
        "location_requirements": [{"format": "remote", "city": "Москва"}],
    },
    {
        "id": 1002, "position": "AI Engineer",
        "url": "/vacancies/1002-ai-engineer",
        "company": {"name": "BCME"}, "incognito_publication": False,
        "salary_description": "", "salary_hidden": True,
        "offer_description": "<p>Разработка AI-агентов и LLM-сервисов.</p>",
        "skills_objects": [
            {"name": "LLM", "slug": None, "is_custom": True},
            {"name": "MCP", "slug": None, "is_custom": True},
        ],
        "location_items": [{"label": "Удалённо", "format": "remote"}],
        "location_requirements": [{"format": "remote"}],
    },
    {
        "id": 1003, "position": "PHP Developer",
        "url": "/vacancies/1003-php-developer",
        "company": {"name": "CCME"}, "incognito_publication": False,
        "salary_description": "от 150 000 ₽/мес", "salary_hidden": False,
        "offer_description": "<p>Разработка на PHP и Laravel.</p>",
        "skills_objects": [{"name": "PHP", "slug": "php", "is_custom": False}],
        "location_items": [{"label": "Санкт-Петербург", "format": "office"}],
        "location_requirements": [{"format": "office", "city": "Санкт-Петербург"}],
    },
]


def make_gm_transport(offers=None, total=None, count=None) -> httpx.MockTransport:
    offers = GM_OFFERS if offers is None else offers
    total = len(offers) if total is None else total

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/api/offers":
            return httpx.Response(404)
        if count is not None:
            count["n"] += 1
        limit = int(request.url.params.get("limit", "100"))
        offset = int(request.url.params.get("offset", "0"))
        page = offers[offset:offset + limit]
        return httpx.Response(200, json={
            "meta": {"total": total, "offset": offset, "limit": limit},
            "offers": page,
            "filters": {"sp": []},
            "current_filters": None,
            "profile_filters": None,
        })

    return httpx.MockTransport(handler)


def test_factory_getmatch():
    assert isinstance(get_source("getmatch", config=CFG, sleep_fn=NO_SLEEP), GetMatchSource)


def test_getmatch_search_prefilter():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert [i["id"] for i in items] == ["1001", "1002"]
    for it in items:
        for f in SEARCH_FIELDS:
            assert f in it
        assert it["source"] == "getmatch"
    assert items[0]["title"] == "Go Developer"
    assert items[0]["company"] == "ACME"
    assert items[0]["salary"] == "от 250 000 до 300 000 ₽/мес"
    assert items[0]["url"] == "https://getmatch.ru/vacancies/1001-go-developer"
    assert items[1]["salary"] == "не указана"


def test_getmatch_search_excludes_nonmatching():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    ids = [i["id"] for i in src.search("R1")]
    assert "1003" not in ids  # PHP не совпадает с ai/llm/python


def test_getmatch_search_params():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, json={
            "meta": {"total": 0, "offset": 0, "limit": 100}, "offers": []})

    src = GetMatchSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    src.search("R1")
    assert captured[0]["limit"] == "100"
    assert captured[0]["offset"] == "0"


def test_getmatch_search_no_keywords():
    src = GetMatchSource(config={}, sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.search("R1")


def test_getmatch_search_fallback_all():
    php_offers = [
        {"id": 2001, "position": "PHP Dev", "url": "/vacancies/2001",
         "company": {"name": "X"}, "incognito_publication": False,
         "salary_description": "", "salary_hidden": False,
         "offer_description": "<p>PHP.</p>", "skills_objects": [],
         "location_items": [], "location_requirements": []},
        {"id": 2002, "position": "Laravel Dev", "url": "/vacancies/2002",
         "company": {"name": "Y"}, "incognito_publication": False,
         "salary_description": "", "salary_hidden": False,
         "offer_description": "<p>Laravel.</p>", "skills_objects": [],
         "location_items": [], "location_requirements": []},
    ]
    src = GetMatchSource(
        config=CFG, transport=make_gm_transport(offers=php_offers), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert [i["id"] for i in items] == ["2001", "2002"]  # нет совпадений -> все


def test_getmatch_search_pagination():
    offers = [
        {"id": 3000 + i, "position": f"Python Dev {i}", "url": f"/vacancies/{3000 + i}",
         "company": {"name": "C"}, "incognito_publication": False,
         "salary_description": "", "salary_hidden": False,
         "offer_description": "<p>Python.</p>", "skills_objects": [],
         "location_items": [], "location_requirements": []}
        for i in range(150)
    ]
    count = {"n": 0}
    src = GetMatchSource(
        config=CFG, transport=make_gm_transport(offers=offers, count=count),
        sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert count["n"] == 2  # 150 офферов по 100 на страницу
    assert len(items) == 150  # все совпадают (python), лимит 200 не сработал


def test_getmatch_search_max_results_cap():
    cfg = dict(CFG, getmatch={"max_results": 2})
    offers = [
        {"id": 4000 + i, "position": f"Python Dev {i}", "url": f"/vacancies/{4000 + i}",
         "company": {"name": "C"}, "incognito_publication": False,
         "salary_description": "", "salary_hidden": False,
         "offer_description": "<p>Python.</p>", "skills_objects": [],
         "location_items": [], "location_requirements": []}
        for i in range(5)
    ]
    src = GetMatchSource(
        config=cfg, transport=make_gm_transport(offers=offers), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert [i["id"] for i in items] == ["4000", "4001"]  # 5 совпадений, лимит 2


def test_getmatch_fetch_details():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    details = src.fetch_details(["1001"])
    assert len(details) == 1
    d = details[0]
    for f in DETAIL_FIELDS:
        assert f in d, f"detail без поля {f}"
    assert d["id"] == "1001"
    assert d["source"] == "getmatch"
    assert d["title"] == "Go Developer"
    assert d["company"] == "ACME"
    assert d["salary"] == "от 250 000 до 300 000 ₽/мес"
    assert d["loc"] == "Москва"
    assert d["remote"] is True
    assert d["skills"] == "Go; PostgreSQL"
    assert "Разработка сервисов на Go и Python." in d["req"]
    assert "<" not in d["req"]
    assert d["url"] == "https://getmatch.ru/vacancies/1001-go-developer"


def test_getmatch_fetch_details_hidden_salary():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    d = src.fetch_details(["1002"])[0]
    assert d["salary"] == "не указана"
    assert d["remote"] is True
    assert d["skills"] == "LLM; MCP"


def test_getmatch_fetch_details_office():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    d = src.fetch_details(["1003"])[0]
    assert d["remote"] is False
    assert d["loc"] == "Санкт-Петербург"


def test_getmatch_fetch_details_not_found():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    assert src.fetch_details(["9999"]) == []


def test_getmatch_fetch_details_captcha():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>Подтвердите, что вы не робот</body></html>")

    src = GetMatchSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError, match="капча"):
        src.fetch_details(["1001"])


def test_getmatch_search_retry_on_503():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={
            "meta": {"total": 1, "offset": 0, "limit": 100}, "offers": [GM_OFFERS[0]]})

    src = GetMatchSource(config=CFG, transport=httpx.MockTransport(handler), sleep_fn=NO_SLEEP)
    items = src.search("R1")
    assert state["n"] == 2
    assert len(items) == 1


def test_getmatch_fetch_details_batch_limit():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    with pytest.raises(SourceError):
        src.fetch_details([str(i) for i in range(11)])


def test_getmatch_fetch_details_empty():
    src = GetMatchSource(config=CFG, sleep_fn=NO_SLEEP)
    assert src.fetch_details([]) == []


def test_getmatch_apply_not_supported():
    src = GetMatchSource(config=CFG, transport=make_gm_transport(), sleep_fn=NO_SLEEP)
    assert src.capabilities["apply"] is False
    with pytest.raises(SourceNotSupported):
        src.apply("1001", "R1", letter="привет")
