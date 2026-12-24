"""Текстовый разбор страниц hh.ru (порт scripts/hh_text.py в core).

hh.ru отдаёт контент страниц вакансий SSR (полный текст в HTML), но это SPA:
h1 пустой, заголовки секций не strong/h2–h5 → разбор ТЕКСТОВЫЙ:
HTML -> строки (приближение document.body.innerText) -> поиск маркеров по строкам.

Макет страницы менялся. Старый: title/salary ПОСЛЕ строки «Сейчас смотрят N
человек». Новый: title/salary ДО этой строки, между ними блок «Опыт работы /
Тип занятости / График / Рабочие часы / Формат работы», заголовок локации
«Где предстоит работать» (было «Где работать»), секции с двоеточием
(«Чем предстоит заниматься:», «Наши ожидания:», «Мы предлагаем:»).
parse_details() понимает оба макета. Строка зрителей может отсутствовать
(варианты страницы) — тогда блок условий режется до кнопки «Откликнуться».

Секции — БЛОЧНАЯ МОДЕЛЬ: каждая известная метка (строка целиком, без учёта
регистра и хвостового ':') начинает блок; содержимое блока — до следующей
известной метки. Блоки одного типа склеиваются (у страницы может быть несколько
«resp»-секций: «Вы будете» + «Примеры задач»; «offer»: «Работа в X — это» +
«А ещё»). «Будет плюсом» идёт в req (nice-to-have), «Условия» — в cond,
футерные маркеры («Вакансия опубликована …», «Задайте вопрос работодателю»)
обрезают блоки. Разорванный заголовок виджета «Преимущества» + «работы в X»
не считается секцией.
"""
from __future__ import annotations

import contextlib
import re
from html.parser import HTMLParser

BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
              "section", "article", "header", "footer", "nav", "aside", "main",
              "table", "tr", "td", "th", "br", "hr", "blockquote", "pre",
              "figure", "figcaption"}
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "iframe"}

CAPTCHA_MARK = "подтвердите, что вы не робот"
VIEWERS_RE = re.compile(r"Сейчас (эту вакансию )?смотрят? \d+ (человек|человека|человечек)", re.I)
SALARY_RE = re.compile(r"₽|уровень дохода не указан", re.I)
REMOTE_RE = re.compile(r"удалённо|удаленно", re.I)
META_RE = re.compile(r"^Вакансия\s+(.+?)\s+в\s+.+, работа в компании\s+(.+)$")

REQ_LABELS = ["наши пожелания к кандидатам", "наши пожелания к кандидату", "требования",
              "что мы ждём", "что ждём от вас", "ожидания", "наши требования",
              "мы рассчитываем, что ты", "нам важно", "что мы ожидаем", "наши ожидания",
              "будет плюсом"]
RESP_LABELS = ["чем предстоит заниматься", "обязанности", "задачи",
               "вы будете", "примеры задач"]
OFFER_LABELS = ["что мы предлагаем", "что предлагаем", "мы предлагаем",
                "преимущества", "а ещё"]
OFFER_PATTERNS = [re.compile(r"^работа в .+ — это$", re.I)]
SKILLS_LABELS = ["ключевые навыки", "навыки"]
LOC_LABELS = ["где предстоит работать", "где работать"]
COND_LABELS = ["условия"]
HEAD_LABELS = ["график", "откликнуться", "задайте вопрос работодателю",
               "о компании и проекте", "основная задача", "как организована команда",
               "что считаем результатом работы", "как откликнуться"]
FOOTER_PREFIXES = ["вакансия опубликована", "задайте вопрос работодателю"]

REQ_SET = set(REQ_LABELS)
RESP_SET = set(RESP_LABELS)
OFFER_SET = set(OFFER_LABELS)
SKILLS_SET = set(SKILLS_LABELS)
LOC_SET = set(LOC_LABELS)
COND_SET = set(COND_LABELS)
HEAD_SET = set(HEAD_LABELS)


class TextExtractor(HTMLParser):
    """HTML -> список строк (приближение document.body.innerText)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._cur: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._cur.append(data)

    def _flush(self) -> None:
        text = "".join(self._cur).strip()
        self._cur = []
        if text:
            self.lines.append(re.sub(r"\s+", " ", text))

    def get_lines(self) -> list[str]:
        self._flush()
        out: list[str] = []
        for ln in self.lines:
            ln = ln.replace("\u200b", "").replace("\ufeff", "").strip()
            if ln and (not out or out[-1] != ln):
                out.append(ln)
        return out


def html_to_lines(html: str) -> list[str]:
    p = TextExtractor()
    with contextlib.suppress(Exception):
        p.feed(html)
    return p.get_lines()


def find_line(lines: list[str], label: str, from_: int = 0) -> int:
    """Индекс первой строки == label (без хвостового ':'), иначе -1."""
    lab = label.rstrip(":").strip().lower()
    for i in range(from_, len(lines)):
        if lines[i].rstrip(":").strip().lower() == lab:
            return i
    return -1


def slice_lines(lines: list[str], a: int, b: int | None = None) -> str:
    if a < 0 or a >= len(lines):
        return ""
    part = lines[a:b] if (b is not None and b > a) else lines[a:]
    return "\n".join(part).replace("\n\n", "\n").strip()


def _looks_like_title(s: str) -> bool:
    if not (5 <= len(s) <= 150):
        return False
    if s in ("Откликнуться", "Связаться", "Войти", "Создать резюме"):
        return False
    if SALARY_RE.search(s) or VIEWERS_RE.search(s):
        return False
    return not (s.startswith("Вакансия ") and "работа в компании" in s)


def _label_type(line: str) -> str | None:
    """Тип секции по строке-метке (exact match, без регистра и хвостового ':')."""
    key = line.rstrip(":").strip().lower()
    if not key:
        return None
    if key in REQ_SET:
        return "req"
    if key in RESP_SET:
        return "resp"
    if key in OFFER_SET:
        return "offer"
    if key in SKILLS_SET:
        return "skills"
    if key in LOC_SET:
        return "loc"
    if key in COND_SET:
        return "cond"
    if key in HEAD_SET:
        return "head"
    if any(p.match(line.strip()) for p in OFFER_PATTERNS):
        return "offer"
    if any(key.startswith(pf) for pf in FOOTER_PREFIXES):
        return "head"
    return None


def _section_blocks(lines: list[str]) -> list[tuple[int, str]]:
    """[(index, type)] всех известных меток, по порядку."""
    blocks: list[tuple[int, str]] = []
    n = len(lines)
    for i, ln in enumerate(lines):
        key = ln.rstrip(":").strip().lower()
        # разорванный заголовок виджета «Преимущества» + «работы в X» — не секция
        if key == "преимущества" and i + 1 < n and lines[i + 1].strip().lower().startswith("работы в "):
            blocks.append((i, "head"))
            continue
        t = _label_type(ln)
        if t:
            blocks.append((i, t))
    return blocks


def _join_header_block(part: list[str]) -> str:
    """Строки блока условий в шапке: 'Оформление:' + 'Трудовой договор' -> склеить."""
    out: list[str] = []
    i = 0
    while i < len(part):
        ln = part[i]
        if ln.endswith(":") and i + 1 < len(part):
            out.append(ln + " " + part[i + 1])
            i += 2
        else:
            out.append(ln)
            i += 1
    return "; ".join(out)


def parse_details(lines: list[str], vid: object) -> dict:
    """Строки страницы вакансии -> {id,title,salary,company,loc,cond,remote,
    req,resp,offer,skills,viewers,captcha}. Понимает старый и новый макеты."""
    text = "\n".join(lines)
    d: dict = {"id": str(vid), "title": "", "salary": "", "company": "", "loc": "",
               "cond": "", "remote": False, "req": "", "resp": "", "offer": "",
               "skills": "", "viewers": "", "captcha": CAPTCHA_MARK in text.lower()}

    vI = -1
    for i, line in enumerate(lines):
        m = VIEWERS_RE.search(line)
        if m:
            vI = i
            d["viewers"] = m.group(0)
            break

    lo, hi = (max(0, vI - 15), min(len(lines), vI + 4)) if vI >= 0 else (0, min(40, len(lines)))
    sI = -1
    for i in range(lo, hi):
        if SALARY_RE.search(lines[i]):
            sI = i
            break
    if sI > 0:
        d["salary"] = lines[sI][:120]
        if _looks_like_title(lines[sI - 1]):
            d["title"] = lines[sI - 1][:150]
    if not d["title"] and lines:
        m = META_RE.match(lines[0])
        if m:
            d["title"] = m.group(1)[:150]
            d["company"] = m.group(2)[:80]

    otI = find_line(lines, "Откликнуться")
    if otI >= 0 and otI + 1 < len(lines):
        c = lines[otI + 1][:80]
        if c and c != "Связаться":
            d["company"] = c

    # условия: блок шапки между salary и строкой зрителей (новый макет);
    # если строки зрителей нет — до кнопки «Откликнуться»;
    # если зрители ДО salary (старый макет) — блок шапки не берём
    if sI >= 0:
        end = vI if vI > sI else (otI if vI < 0 else -1)
        if end > sI:
            d["cond"] = _join_header_block(lines[sI + 1:end])[:250]

    # секции: блочная модель
    blocks = _section_blocks(lines)
    sections: dict[str, list[str]] = {"req": [], "resp": [], "offer": [], "skills": [],
                                      "loc": [], "cond": []}
    for k, (i, t) in enumerate(blocks):
        end = blocks[k + 1][0] if k + 1 < len(blocks) else len(lines)
        content = slice_lines(lines, i + 1, end)
        if content and t in sections:
            sections[t].append(content)

    d["req"] = "\n".join(sections["req"])[:1500]
    d["resp"] = "\n".join(sections["resp"])[:1200]
    d["offer"] = "\n".join(sections["offer"])[:800]
    d["skills"] = "\n".join(sections["skills"])[:300]
    if not d["cond"]:
        d["cond"] = "\n".join(sections["cond"])[:250]
    loc_parts = [line for c in sections["loc"] for line in c.split("\n")
                 if not line.startswith("Показать на")]
    d["loc"] = "\n".join(loc_parts)[:150]

    d["remote"] = bool(REMOTE_RE.search(d["cond"] + " " + d["offer"]))
    return d
