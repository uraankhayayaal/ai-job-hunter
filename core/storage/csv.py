"""CSV/JSON-бэкенд данных (порт scripts/storage.py).

Хранит data/*.csv и data/state.json в data_dir workspace. source всегда 'hh'
(односурсный режим); при чтении строкам добавляется ключ source.
"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import os
from typing import TYPE_CHECKING

from core.dates import parse_date, today_str
from core.models import (
    APPLICATION_CSV_FIELDS,
    DEFAULT_SOURCE,
    RESEARCH_CSV_FIELDS,
    VACANCY_CSV_FIELDS,
)
from core.profile import parse_excluded_companies, parse_resume_hashes
from core.storage.base import Storage

if TYPE_CHECKING:
    from core.workspace import Workspace

VACANCIES_FILE = "vacancies.csv"
APPLICATIONS_FILE = "applications.csv"
RESEARCH_FILE = "vacancies_research.csv"
STATE_FILE = "state.json"
PROFILE_FILE = "PROFILE.md"
RESUMES_FILE = "resumes.json"


def atomic_write(path: str, text: str) -> None:
    """Запись через временный файл + rename (атомарно, без полудога)."""
    import tempfile

    path = os.path.abspath(path)
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _csv_text(columns: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: (r.get(c) or "") for c in columns})
    return buf.getvalue()


class CsvStorage(Storage):
    def __init__(self, ws: Workspace):
        self.ws = ws
        self.data_dir = str(ws.data_dir_path)

    # ------------------------------------------------------------- пути
    def _path(self, name: str) -> str:
        return os.path.join(self.data_dir, name)

    # ------------------------------------------------------------- вакансии
    def load_vacancies(self, resume: str | None = None) -> list[dict]:
        p = self._path(VACANCIES_FILE)
        if not os.path.exists(p):
            return []
        with open(p, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r.setdefault("source", DEFAULT_SOURCE)
        if resume is not None:
            rows = [r for r in rows if (r.get("резюме") or "").strip() == resume.strip()]
        return rows

    def save_vacancies(self, rows: list[dict]) -> None:
        atomic_write(self._path(VACANCIES_FILE), _csv_text(VACANCY_CSV_FIELDS, rows))

    def upsert_vacancy(self, row: dict) -> tuple[list[dict], bool]:
        rows = self.load_vacancies()
        k = ((row.get("id") or "").strip(), (row.get("резюме") or "").strip())
        for i, r in enumerate(rows):
            if ((r.get("id") or "").strip(), (r.get("резюме") or "").strip()) == k:
                for col in VACANCY_CSV_FIELDS:
                    v = (row.get(col) or "").strip()
                    if v:
                        rows[i][col] = v
                self.save_vacancies(rows)
                return rows, False
        rows.append({c: (row.get(c) or "").strip() for c in VACANCY_CSV_FIELDS})
        rows[-1]["source"] = DEFAULT_SOURCE
        self.save_vacancies(rows)
        return rows, True

    def find_vacancy(
        self, vacancy_id: str, resume: str, source: str = DEFAULT_SOURCE
    ) -> dict | None:
        for r in self.load_vacancies():
            if (
                (r.get("id") or "").strip() == str(vacancy_id).strip()
                and (r.get("резюме") or "").strip() == resume.strip()
                and (r.get("source") or DEFAULT_SOURCE) == source
            ):
                return r
        return None

    # ------------------------------------------------------------- отклики
    def load_applications(self, resume: str | None = None) -> list[dict]:
        p = self._path(APPLICATIONS_FILE)
        if not os.path.exists(p):
            return []
        with open(p, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r.setdefault("source", DEFAULT_SOURCE)
        if resume is not None:
            rows = [r for r in rows if (r.get("резюме") or "").strip() == resume.strip()]
        return rows

    def save_applications(self, rows: list[dict]) -> None:
        atomic_write(self._path(APPLICATIONS_FILE), _csv_text(APPLICATION_CSV_FIELDS, rows))

    def upsert_application(self, row: dict) -> tuple[list[dict], bool]:
        rows = self.load_applications()
        k = (
            (row.get("вакансия_id") or "").strip(),
            (row.get("резюме") or "").strip(),
            (row.get("дата") or "").strip(),
        )
        for i, r in enumerate(rows):
            if (
                (r.get("вакансия_id") or "").strip(),
                (r.get("резюме") or "").strip(),
                (r.get("дата") or "").strip(),
            ) == k:
                for col in APPLICATION_CSV_FIELDS:
                    v = (row.get(col) or "").strip()
                    if v:
                        rows[i][col] = v
                self.save_applications(rows)
                return rows, False
        rows.append({c: (row.get(c) or "").strip() for c in APPLICATION_CSV_FIELDS})
        rows[-1]["source"] = DEFAULT_SOURCE
        self.save_applications(rows)
        return rows, True

    def latest_application(self, vacancy_id: str) -> dict | None:
        best, best_d = None, None
        for r in self.load_applications():
            if (r.get("вакансия_id") or "").strip() != str(vacancy_id).strip():
                continue
            d = parse_date(r.get("дата"))
            if best is None or (d is not None and (best_d is None or d >= best_d)):
                best, best_d = r, d
        return best

    # ------------------------------------------------------------- research
    def load_research(self) -> list[dict]:
        p = self._path(RESEARCH_FILE)
        if not os.path.exists(p):
            return []
        with open(p, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r.setdefault("source", DEFAULT_SOURCE)
        return rows

    def append_research_event(self, event: dict) -> dict:
        p = self._path(RESEARCH_FILE)
        row = {c: (event.get(c) or "").strip() for c in RESEARCH_CSV_FIELDS}
        row["source"] = DEFAULT_SOURCE
        if not os.path.exists(p):
            atomic_write(p, _csv_text(RESEARCH_CSV_FIELDS, [row]))
        else:
            with open(p, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=RESEARCH_CSV_FIELDS, extrasaction="ignore")
                w.writerow(row)
        return row

    # ------------------------------------------------------------- state
    def load_state(self) -> dict:
        p = self._path(STATE_FILE)
        empty = {"version": 1, "updated": today_str(), "processed": {"R1": [], "R2": []}}
        if not os.path.exists(p):
            return empty
        try:
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            return empty
        st.setdefault("version", 1)
        st.setdefault("updated", "")
        proc = st.setdefault("processed", {})
        for r in ("R1", "R2"):
            proc.setdefault(r, [])
        return st

    def save_state(self, state: dict) -> None:
        state["updated"] = today_str()
        atomic_write(self._path(STATE_FILE), json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    def mark_processed(self, resume: str, ids: list[str]) -> dict:
        st = self.load_state()
        seen = set(st["processed"].get(resume, []))
        for i in ids:
            i = str(i).strip()
            if i and i not in seen:
                st["processed"].setdefault(resume, []).append(i)
                seen.add(i)
        self.save_state(st)
        return st

    # ------------------------------------------------------------- профиль
    def _profile_text(self) -> str:
        p = self._path(PROFILE_FILE)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()

    def load_excluded_companies(self) -> list[dict]:
        return parse_excluded_companies(self._profile_text())

    def load_resume_hashes(self) -> dict[str, str]:
        return parse_resume_hashes(self._profile_text())

    def save_profile(
        self, excluded: list[dict], hashes: dict[str, str], raw: str = ""
    ) -> None:
        if raw:
            atomic_write(self._path(PROFILE_FILE), raw)

    # ------------------------------------------------------------- резюме
    def load_resumes(self) -> dict[str, dict]:
        p = self._path(RESUMES_FILE)
        if not os.path.exists(p):
            return {}
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def upsert_resume(
        self,
        slot: str,
        role: str | None = None,
        resume_hash: str | None = None,
        keywords: dict | None = None,
        title: str | None = None,
    ) -> dict:
        slot = slot.strip()
        data = self.load_resumes()
        rec = dict(data.get(slot) or {})
        if role:
            rec["role"] = role
        if resume_hash:
            rec["resume_hash"] = resume_hash
        if keywords:
            rec["keywords"] = keywords
        if title:
            rec["title"] = title
        data[slot] = rec
        atomic_write(self._path(RESUMES_FILE), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return rec
