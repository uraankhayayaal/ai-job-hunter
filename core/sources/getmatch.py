"""Адаптер GetMatch (getmatch.ru, JobSource): поиск + детали по публичному API.

Доступ — публичный HTTP API без auth и антибота: GET {base}/api/offers
(limit/offset-пагинация, meta.total). Ответ содержит полные данные вакансии
(описание HTML, навыки, зарплата, локация, компания), поэтому детали —
локальный lookup из закэшированных офферов (без второго запроса).
Поиск: GetMatch фильтрует только по sp/pl slug (нет free-text), поэтому
адаптер тянет активные офферы и предфильтрует по ключевым словам резюме
(слова strong+medium из config.triage.keywords, word-boundary вхождение в
title+skills+description); пустой результат -> все офферы. Лимит результата
— getmatch.max_results (по умолчанию 200), чтобы не раздувать пул.
apply/sync_statuses/boost/chats/resume_* — не поддерживаются (ручной режим,
базовый SourceNotSupported). `transport` — injectable httpx.BaseTransport
(тесты). Капча -> CaptchaError (решить вручную и повторить).
"""
from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from core.sources.base import CaptchaError, JobSource, SourceError
from core.sources.hh_text import CAPTCHA_MARK, html_to_lines
from core.sources.registry import register_source

GETMATCH_SOURCE = "getmatch"

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]
BASE_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "ru,en;q=0.8",
}
RETRY_STATUSES = (429, 500, 502, 503, 504)

API_OFFERS = "/api/offers"
PAGE_LIMIT = 100
MAX_OFFERS = 1000  # safety-кап на общее число офферов
DEFAULT_MAX_RESULTS = 200
REQ_TEXT_LIMIT = 4000

# Нормализация: lower, всё кроме букв/цифр (ru+en) -> пробел, сжатие пробелов.
_NON_WORD_RE = re.compile(r"[^0-9a-zа-яё]+")
_WS_RE = re.compile(r"\s+")

# Плейсхолдеры скрытых компаний.
HIDDEN_COMPANY_NAMES = ("Компания скрыта", "Скрытая компания", "Company is hidden")


def _norm(s: str) -> str:
    """Нормализация для поиска слов: lower + non-word -> пробел."""
    return _WS_RE.sub(" ", _NON_WORD_RE.sub(" ", s.lower())).strip()


def _kw_pattern(kw: str) -> re.Pattern[str]:
    """Word-boundary паттерн нормализованного ключевого слова."""
    return re.compile(r"\b" + re.escape(_norm(kw)) + r"\b")


@register_source("getmatch")
class GetMatchSource(JobSource):
    """Адаптер getmatch.ru: JSON-API поиск и локальные детали, отклики — вручную.

    `transport` — injectable httpx.BaseTransport (тесты). Задержки между
    страницами — delay_min..delay_max (config.getmatch / config.fetch).
    """

    name = "getmatch"

    def __init__(
        self,
        config: dict | None = None,
        base_url: str = "https://getmatch.ru",
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._config = config or {}
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep_fn
        self._rng = rng or random.Random()
        gm_cfg = self._config.get("getmatch", {})
        fetch_cfg = self._config.get("fetch", {})
        self._timeout = float(gm_cfg.get("timeout", fetch_cfg.get("timeout", 25)))
        self._delay_min = float(gm_cfg.get("delay_min", fetch_cfg.get("delay_min", 1.2)))
        self._delay_max = float(gm_cfg.get("delay_max", fetch_cfg.get("delay_max", 2.2)))
        self._batch_limit = int(
            gm_cfg.get("batch_limit", fetch_cfg.get("batch_limit", 50))
        )
        self._max_results = int(gm_cfg.get("max_results", DEFAULT_MAX_RESULTS))
        self._offers: dict[str, dict] | None = None  # кэш всех офферов (id -> offer)
        self._offer_texts: dict[str, str] = {}  # id -> нормализованный текст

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

    # -- поиск ---------------------------------------------------------------

    def _keywords_for(self, resume_slot: str) -> list[str]:
        slot = resume_slot.strip().upper()
        kw = self._config.get("triage", {}).get("keywords", {}).get(slot, {})
        words = [str(w) for w in list(kw.get("strong", [])) + list(kw.get("medium", []))]
        if not words:
            raise SourceError(f"нет ключевых слов для {slot} в config.triage.keywords")
        return words

    def _load_offers(self) -> dict[str, dict]:
        """Все активные офферы (пагинация limit/offset), кэш на экземпляр."""
        if self._offers is not None:
            return self._offers
        offers: dict[str, dict] = {}
        offset = 0
        while True:
            data = self._get_json(
                API_OFFERS, params={"limit": PAGE_LIMIT, "offset": offset}
            )
            page = data.get("offers") or []
            if not page:
                break
            for o in page:
                oid = str(o.get("id", "")).strip()
                if oid:
                    offers[oid] = o
            offset += len(page)
            total = int((data.get("meta") or {}).get("total") or 0)
            if total and offset >= total:
                break
            if len(offers) >= MAX_OFFERS:
                break
            self._sleep(self._rng.uniform(self._delay_min, self._delay_max))
        self._offers = offers
        return offers

    def _offer_text(self, offer: dict) -> str:
        """Нормализованный поисковый текст оффера (title+skills+description)."""
        title = str(offer.get("position") or "")
        skills = " ".join(
            str(s.get("name") or "") for s in (offer.get("skills_objects") or [])
        )
        desc = " ".join(html_to_lines(str(offer.get("offer_description") or "")))
        return _norm(f"{title} {skills} {desc}")

    def search(
        self,
        resume_slot: str,
        page: int = 0,
        per_page: int = 50,
        **kw: Any,
    ) -> list[dict]:
        """Список search-item общей схемы. GetMatch — без free-text поиска:
        предфильтр по ключевым словам резюме (word-boundary в
        title+skills+description), лимит max_results; пустой результат ->
        все офферы (в пределах лимита). `page`/`per_page` — формальность
        (полный набор отдаётся одним вызовом)."""
        patterns = [_kw_pattern(w) for w in self._keywords_for(resume_slot)]
        offers = self._load_offers()
        matched: list[dict] = []
        for oid, offer in offers.items():
            if oid not in self._offer_texts:
                self._offer_texts[oid] = self._offer_text(offer)
            text = self._offer_texts[oid]
            if any(p.search(text) for p in patterns):
                matched.append(offer)
        if not matched:
            matched = list(offers.values())
        return [self._to_search_item(o) for o in matched[: self._max_results]]

    # -- детали --------------------------------------------------------------

    def fetch_details(self, ids: list[str]) -> list[dict]:
        """Список detail-объектов общей схемы. Детали — локальный lookup из
        закэшированных офферов (поиск уже вернул полные данные); неизвестные
        id пропускаются. Капча -> CaptchaError (решить вручную и повторить)."""
        ids = [str(i).strip() for i in ids if str(i).strip()]
        if not ids:
            return []
        if len(ids) > self._batch_limit:
            raise SourceError(f"слишком много id: {len(ids)} > batch_limit={self._batch_limit}")
        offers = self._load_offers()
        details: list[dict] = []
        for vid in ids:
            offer = offers.get(vid)
            if offer is None:
                continue
            details.append(self._to_detail(offer))
        return details

    # -- маппинг -------------------------------------------------------------

    def _company(self, offer: dict) -> str:
        company = (offer.get("company") or {}).get("name") or ""
        if offer.get("incognito_publication") or company in HIDDEN_COMPANY_NAMES:
            return ""
        return str(company).strip()

    def _salary(self, offer: dict) -> str:
        if offer.get("salary_hidden"):
            return "не указана"
        return str(offer.get("salary_description") or "").strip() or "не указана"

    def _url(self, offer: dict) -> str:
        rel = str(offer.get("url") or "").strip()
        if rel.startswith("http"):
            return rel
        if rel:
            return f"{self._base_url}{rel if rel.startswith('/') else '/' + rel}"
        return f"{self._base_url}/vacancies/{offer.get('id', '')}"

    def _to_search_item(self, offer: dict) -> dict:
        return {
            "id": str(offer.get("id", "")).strip(),
            "source": GETMATCH_SOURCE,
            "company": self._company(offer),
            "title": str(offer.get("position") or "").strip(),
            "url": self._url(offer),
            "salary": self._salary(offer),
        }

    def _to_detail(self, offer: dict) -> dict:
        loc_items = offer.get("location_items") or []
        loc = "; ".join(
            str(li.get("label") or "").strip()
            for li in loc_items
            if str(li.get("label") or "").strip()
        ).strip()
        loc_reqs = offer.get("location_requirements") or []
        remote = any(
            str(lr.get("format") or "").strip().lower() == "remote" for lr in loc_reqs
        )
        skills = "; ".join(
            str(s.get("name") or "").strip()
            for s in (offer.get("skills_objects") or [])
            if str(s.get("name") or "").strip()
        )
        req_text = "\n".join(
            html_to_lines(str(offer.get("offer_description") or ""))
        )[:REQ_TEXT_LIMIT]
        return {
            "id": str(offer.get("id", "")).strip(),
            "source": GETMATCH_SOURCE,
            "company": self._company(offer),
            "title": str(offer.get("position") or "").strip(),
            "url": self._url(offer),
            "salary": self._salary(offer),
            "loc": loc,
            "cond": loc,
            "remote": remote,
            "req": req_text,
            "resp": "",
            "offer": loc,
            "skills": skills,
        }

    # -- HTTP ----------------------------------------------------------------

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        url = f"{self._base_url}{path}"
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = self._rng.choice(UA_LIST)
        last_exc: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(
                    timeout=self._timeout, transport=self._transport, headers=headers
                ) as client:
                    resp = client.get(url, params=params)
                if resp.status_code in RETRY_STATUSES:
                    if attempt == 1:
                        self._sleep(5.0)
                        continue
                    raise SourceError(
                        f"getmatch.ru: {resp.status_code} после повтора: {url}"
                    )
                if resp.status_code in (401, 403):
                    raise SourceError(
                        f"getmatch.ru: доступ запрещён ({resp.status_code}): {url}"
                    )
                if resp.status_code >= 400:
                    raise SourceError(f"getmatch.ru: {resp.status_code}: {url}")
                text = resp.text
                if CAPTCHA_MARK in text.lower():
                    raise CaptchaError(f"getmatch.ru: капча на {url}")
                return resp.json()
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 1:
                    self._sleep(5.0)
                    continue
                raise SourceError(f"getmatch.ru: сетевая ошибка: {exc}") from exc
        raise SourceError(f"getmatch.ru: сетевая ошибка: {last_exc}")
