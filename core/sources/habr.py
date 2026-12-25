"""Адаптер Habr Career (career.habr.com, JobSource): поиск + детали.

Доступ — SSR HTML (публичного API для соискателей нет; /api — только для
работодателей/CRM).
Поиск: GET {base}/vacancies?type=all&q={query}&page={N} (page — с 1, 25
вакансий на страницу); query = strong+medium ключи из config.triage.keywords.
Детали: GET {base}/vacancies/{id} (SSR HTML): h1-заголовок, зарплата
(basic-salary / «не указана»), чипы секций «Требования» (специальность,
уровень, навыки) и «Условия» (локация, удалёнка), компания, описание
(vacancy-description__text).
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
from core.sources.hh_text import CAPTCHA_MARK, REMOTE_RE, html_to_lines
from core.sources.registry import register_source

HABR_SOURCE = "habr"

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
}
RETRY_STATUSES = (429, 500, 502, 503, 504)

# Карточка в списке: старт — <div class="vacancy-card"> или
# <div class="vacancy-card vacancy-card--bp ..."> (не vacancy-card__*).
CARD_START_RE = re.compile(r'<div class="vacancy-card(?=[\s"])')
TOTAL_RE = re.compile(r"Найдено\s+([\d\s]+)\s+ваканс")
CARD_ID_RE = re.compile(r'href="/vacancies/(\d+)"')
CARD_TITLE_RE = re.compile(r'vacancy-card__title-link[^>]*>([^<]+)<')
CARD_COMPANY_RE = re.compile(r'vacancy-card__company.*?link-comp[^>]*>([^<]+)</a>', re.S)
CARD_SALARY_RE = re.compile(r'class="basic-salary">([^<]+)<')

DETAIL_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S)
DETAIL_SALARY_RE = re.compile(r'vacancy-header__salary.*?class="basic-salary">([^<]+)<', re.S)
DETAIL_COMPANY_RE = re.compile(r'vacancy-company__title.*?link-comp[^>]*>([^<]+)</a>', re.S)
SECTION_H2_RE = re.compile(r"<h2[^>]*content-section__title[^>]*>([^<]+)</h2>")
CHIP_ICON_RE = re.compile(r'chip-with-icon__text">([^<]+)<')
CHIP_PLAIN_RE = re.compile(r'chip-without-icon__text">([^<]+)<')
TAG_RE = re.compile(r"<[^>]+>")
DIV_TOKEN_RE = re.compile(r"<div[\s>]|</div>")

REQ_TEXT_LIMIT = 4000


def _strip_tags(s: str) -> str:
    return TAG_RE.sub("", s)


def _extract_div(html: str, class_name: str) -> str:
    """Внутренний HTML первого <div class="...class_name..."> (баланс div'ов)."""
    m = re.search(
        r'<div[^>]*class="[^"]*' + re.escape(class_name) + r'[^"]*"[^>]*>', html
    )
    if not m:
        return ""
    pos = m.end()
    depth = 1
    for tm in DIV_TOKEN_RE.finditer(html, pos):
        depth += -1 if tm.group(0).startswith("</") else 1
        if depth == 0:
            return html[pos:tm.start()]
    return html[pos:]


def _detail_sections(html: str) -> dict[str, str]:
    """HTML-блоки секций по h2.content-section__title (до следующего h2)."""
    ms = list(SECTION_H2_RE.finditer(html))
    out: dict[str, str] = {}
    for i, m in enumerate(ms):
        title = m.group(1).strip()
        end = ms[i + 1].start() if i + 1 < len(ms) else m.end() + 8000
        out.setdefault(title, html[m.end():end])
    return out


@register_source("habr")
class HabrSource(JobSource):
    """Адаптер career.habr.com: HTML-поиск и HTML-детали, отклики — вручную.

    `transport` — injectable httpx.BaseTransport (тесты). Задержки между
    запросами деталей — delay_min..delay_max (config.fetch / config.habr).
    """

    name = "habr"

    def __init__(
        self,
        config: dict | None = None,
        base_url: str = "https://career.habr.com",
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._config = config or {}
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep_fn
        self._rng = rng or random.Random()
        habr_cfg = self._config.get("habr", {})
        fetch_cfg = self._config.get("fetch", {})
        self._timeout = float(habr_cfg.get("timeout", fetch_cfg.get("timeout", 25)))
        self._delay_min = float(habr_cfg.get("delay_min", fetch_cfg.get("delay_min", 1.2)))
        self._delay_max = float(habr_cfg.get("delay_max", fetch_cfg.get("delay_max", 2.2)))
        self._batch_limit = int(
            habr_cfg.get("batch_limit", fetch_cfg.get("batch_limit", 50))
        )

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

    def search(
        self,
        resume_slot: str,
        page: int = 0,
        per_page: int = 50,
        **kw: Any,
    ) -> list[dict]:
        """Список search-item общей схемы (страница поиска, page — с 0)."""
        keywords = " ".join(self._keywords_for(resume_slot))
        params = {"type": "all", "q": keywords, "page": page + 1}
        html = self._get_html(f"{self._base_url}/vacancies", params=params)
        items = self._parse_search(html)
        return items[:per_page] if per_page else items

    def _parse_search(self, html: str) -> list[dict]:
        items: list[dict] = []
        starts = [m.start() for m in CARD_START_RE.finditer(html)]
        for i, start in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(html)
            item = self._parse_card(html[start:end])
            if item:
                items.append(item)
        return items

    def _parse_card(self, part: str) -> dict | None:
        m = CARD_ID_RE.search(part)
        if not m:
            return None
        vid = m.group(1)
        t = CARD_TITLE_RE.search(part)
        c = CARD_COMPANY_RE.search(part)
        s = CARD_SALARY_RE.search(part)
        return {
            "id": vid,
            "source": HABR_SOURCE,
            "company": c.group(1).strip() if c else "",
            "title": t.group(1).strip() if t else "",
            "url": f"{self._base_url}/vacancies/{vid}",
            "salary": s.group(1).strip() if s else "не указана",
        }

    # -- детали --------------------------------------------------------------

    def fetch_details(self, ids: list[str]) -> list[dict]:
        """Список detail-объектов общей схемы. Капча -> CaptchaError (решить
        вручную и повторить); 404/410 и сетевые сбои пропускаются."""
        ids = [str(i).strip() for i in ids if str(i).strip()]
        if not ids:
            return []
        if len(ids) > self._batch_limit:
            raise SourceError(f"слишком много id: {len(ids)} > batch_limit={self._batch_limit}")
        details: list[dict] = []
        for i, vid in enumerate(ids):
            if i:
                self._sleep(self._rng.uniform(self._delay_min, self._delay_max))
            try:
                detail, status = self._fetch_one(vid)
            except SourceError as exc:
                if "капча" in str(exc):
                    raise
                continue
            if status != "ok":
                continue
            details.append(detail)
        return details

    def _fetch_one(self, vid: str) -> tuple[dict, str]:
        url = f"{self._base_url}/vacancies/{vid}"
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = self._rng.choice(UA_LIST)
        last_exc: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(
                    timeout=self._timeout, transport=self._transport, headers=headers
                ) as client:
                    resp = client.get(url)
                if resp.status_code in RETRY_STATUSES:
                    if attempt == 1:
                        self._sleep(5.0)
                        continue
                    raise SourceError(
                        f"career.habr.com: {resp.status_code} после повтора: {url}"
                    )
                if resp.status_code in (404, 410):
                    return {}, "closed"
                if resp.status_code >= 400:
                    raise SourceError(f"career.habr.com: {resp.status_code}: {url}")
                html = resp.text
                if CAPTCHA_MARK in html.lower():
                    raise CaptchaError(f"career.habr.com: капча на {url}")
                d = self._parse_detail(html, vid)
                if not d["title"]:
                    return {}, "failed"
                return d, "ok"
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 1:
                    self._sleep(5.0)
                    continue
                raise SourceError(f"career.habr.com: сетевая ошибка: {exc}") from exc
        raise SourceError(f"career.habr.com: сетевая ошибка: {last_exc}")

    def _parse_detail(self, html: str, vid: str) -> dict:
        url = f"{self._base_url}/vacancies/{vid}"
        t = DETAIL_H1_RE.search(html)
        title = _strip_tags(t.group(1)).strip() if t else ""
        sal = DETAIL_SALARY_RE.search(html)
        salary = sal.group(1).strip() if sal else "не указана"
        c = DETAIL_COMPANY_RE.search(html)
        company = c.group(1).strip() if c else ""

        sections = _detail_sections(html)
        req_chips = CHIP_ICON_RE.findall(sections.get("Требования", "")) + \
            CHIP_PLAIN_RE.findall(sections.get("Требования", ""))
        cond_chips = CHIP_ICON_RE.findall(sections.get("Условия", "")) + \
            CHIP_PLAIN_RE.findall(sections.get("Условия", ""))
        remote = bool(REMOTE_RE.search(" ".join(req_chips + cond_chips)))
        loc = next((x for x in cond_chips if not REMOTE_RE.search(x)), "")
        cond = "; ".join(cond_chips)
        skills = "; ".join(req_chips)

        desc_html = _extract_div(html, "vacancy-description__text")
        req_text = "\n".join(html_to_lines(desc_html))[:REQ_TEXT_LIMIT]

        return {
            "id": vid,
            "source": HABR_SOURCE,
            "company": company,
            "title": title,
            "url": url,
            "salary": salary,
            "loc": loc,
            "cond": cond,
            "remote": remote,
            "req": req_text,
            "resp": "",
            "offer": cond,
            "skills": skills,
        }

    # -- HTTP ----------------------------------------------------------------

    def _get_html(self, url: str, params: dict | None = None) -> str:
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
                        f"career.habr.com: {resp.status_code} после повтора: {url}"
                    )
                if resp.status_code in (401, 403):
                    raise SourceError(
                        f"career.habr.com: доступ запрещён ({resp.status_code}): {url}"
                    )
                if resp.status_code >= 400:
                    raise SourceError(f"career.habr.com: {resp.status_code}: {url}")
                return resp.text
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 1:
                    self._sleep(5.0)
                    continue
                raise SourceError(f"career.habr.com: сетевая ошибка: {exc}") from exc
        raise SourceError(f"career.habr.com: сетевая ошибка: {last_exc}")
