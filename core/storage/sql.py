"""SQL-бэкенд данных (Postgres, SQLAlchemy Core).

Данные изолированы по user_id. Канонические строки (русские ключи) мапятся на
английские колонки через core.models. Семантика upsert совпадает с CSV:
пустые значения не затирают существующие.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import create_engine, delete, func, insert, select, update
from sqlalchemy.engine import Engine

from core.dates import parse_date, today_str
from core.models import (
    APPLICATION_SQL,
    DEFAULT_SOURCE,
    RESEARCH_CSV_FIELDS,
    VACANCY_DATE_FIELDS,
    VACANCY_SQL,
    _int_or_none,
    application_from_sql,
    application_to_sql,
    research_from_sql,
    research_to_sql,
    vacancy_from_sql,
    vacancy_to_sql,
)
from core.sql_schema import (
    applications,
    cycles,
    llm_usage,
    processed_payments,
    profile,
    receipts,
    resumes,
    resumes_history,
    state,
    subscription,
    token_balance,
    user_llm,
    user_settings,
    vacancies,
    vacancies_research,
)
from core.storage.base import Storage

if TYPE_CHECKING:
    from core.workspace import Workspace


class SqlStorage(Storage):
    def __init__(self, ws: Workspace, engine: Engine | None = None):
        self.ws = ws
        self.user_id = int(ws.user_id)
        if engine is not None:
            self.engine = engine
            self._owns_engine = False
        else:
            url = ws.db_url
            if not url:
                raise ValueError("SqlStorage требует Workspace с db_url")
            self.engine = create_engine(url, future=True)
            self._owns_engine = True

    def close(self) -> None:
        if self._owns_engine:
            self.engine.dispose()

    # ------------------------------------------------------------- вакансии
    def load_vacancies(self, resume: str | None = None) -> list[dict]:
        stmt = select(vacancies).where(vacancies.c.user_id == self.user_id)
        if resume is not None:
            stmt = stmt.where(vacancies.c.resume_slot == resume.strip())
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [vacancy_from_sql(dict(r)) for r in rows]

    def save_vacancies(self, rows: list[dict]) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(vacancies).where(vacancies.c.user_id == self.user_id))
            for row in rows:
                conn.execute(
                    insert(vacancies).values(user_id=self.user_id, **vacancy_to_sql(row))
                )

    def upsert_vacancy(self, row: dict) -> tuple[list[dict], bool]:
        src = (row.get("source") or "").strip() or DEFAULT_SOURCE
        vid = (row.get("id") or "").strip()
        slot = (row.get("резюме") or "").strip()
        pk = (
            (vacancies.c.user_id == self.user_id)
            & (vacancies.c.source == src)
            & (vacancies.c.id == vid)
            & (vacancies.c.resume_slot == slot)
        )
        with self.engine.begin() as conn:
            existing = conn.execute(select(vacancies).where(pk)).mappings().first()
            if existing:
                updates = self._nonempty_updates(
                    row, VACANCY_SQL, VACANCY_DATE_FIELDS, frozenset({"fit_score"})
                )
                if updates:
                    conn.execute(update(vacancies).where(pk).values(**updates))
                created = False
            else:
                conn.execute(insert(vacancies).values(user_id=self.user_id, **vacancy_to_sql(row)))
                created = True
        return self.load_vacancies(), created

    def find_vacancy(
        self, vacancy_id: str, resume: str, source: str = DEFAULT_SOURCE
    ) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(vacancies).where(
                    (vacancies.c.user_id == self.user_id)
                    & (vacancies.c.source == source)
                    & (vacancies.c.id == str(vacancy_id).strip())
                    & (vacancies.c.resume_slot == resume.strip())
                )
            ).mappings().first()
        return vacancy_from_sql(dict(row)) if row else None

    # ------------------------------------------------------------- отклики
    def load_applications(self, resume: str | None = None) -> list[dict]:
        stmt = select(applications).where(applications.c.user_id == self.user_id)
        if resume is not None:
            stmt = stmt.where(applications.c.resume_slot == resume.strip())
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [application_from_sql(dict(r)) for r in rows]

    def save_applications(self, rows: list[dict]) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(applications).where(applications.c.user_id == self.user_id))
            for row in rows:
                conn.execute(
                    insert(applications).values(user_id=self.user_id, **application_to_sql(row))
                )

    def upsert_application(self, row: dict) -> tuple[list[dict], bool]:
        src = (row.get("source") or "").strip() or DEFAULT_SOURCE
        vid = (row.get("вакансия_id") or "").strip()
        slot = (row.get("резюме") or "").strip()
        date = parse_date((row.get("дата") or "").strip())
        pk = (
            (applications.c.user_id == self.user_id)
            & (applications.c.source == src)
            & (applications.c.vacancy_id == vid)
            & (applications.c.resume_slot == slot)
            & (applications.c.applied_at == date)
        )
        with self.engine.begin() as conn:
            existing = conn.execute(select(applications).where(pk)).mappings().first()
            if existing:
                updates = self._nonempty_updates(row, APPLICATION_SQL, frozenset({"дата"}))
                if updates:
                    conn.execute(update(applications).where(pk).values(**updates))
                created = False
            else:
                conn.execute(
                    insert(applications).values(user_id=self.user_id, **application_to_sql(row))
                )
                created = True
        return self.load_applications(), created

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
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(vacancies_research)
                .where(vacancies_research.c.user_id == self.user_id)
                .order_by(vacancies_research.c.id)
            ).mappings().all()
        return [research_from_sql(dict(r)) for r in rows]

    def append_research_event(self, event: dict) -> dict:
        with self.engine.begin() as conn:
            conn.execute(
                insert(vacancies_research).values(user_id=self.user_id, **research_to_sql(event))
            )
        out = {c: (event.get(c) or "").strip() for c in RESEARCH_CSV_FIELDS}
        out["source"] = (event.get("source") or "").strip() or DEFAULT_SOURCE
        return out

    # ------------------------------------------------------------- state
    def load_state(self) -> dict:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(state).where(state.c.user_id == self.user_id)
            ).mappings().all()
        processed: dict[str, list[str]] = {"R1": [], "R2": []}
        latest = None
        for r in rows:
            slot = r["resume_slot"]
            processed.setdefault(slot, []).append(r["vacancy_id"])
            if r["processed_at"] and (latest is None or r["processed_at"] > latest):
                latest = r["processed_at"]
        updated = latest.date().isoformat() if latest else today_str()
        return {"version": 1, "updated": updated, "processed": processed}

    def save_state(self, data: dict) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(state).where(state.c.user_id == self.user_id))
            for slot, ids in data.get("processed", {}).items():
                for vid in ids:
                    conn.execute(
                        insert(state).values(
                            user_id=self.user_id, resume_slot=slot, vacancy_id=str(vid)
                        )
                    )

    def mark_processed(self, resume: str, ids: list[str]) -> dict:
        st = self.load_state()
        seen = set(st["processed"].get(resume, []))
        new_ids: list[str] = []
        for i in ids:
            i = str(i).strip()
            if i and i not in seen:
                st["processed"].setdefault(resume, []).append(i)
                seen.add(i)
                new_ids.append(i)
        if new_ids:
            with self.engine.begin() as conn:
                for vid in new_ids:
                    conn.execute(
                        insert(state).values(
                            user_id=self.user_id, resume_slot=resume, vacancy_id=vid
                        )
                    )
        return st

    # ------------------------------------------------------------- профиль
    def _profile_row(self, conn):
        return conn.execute(
            select(profile).where(profile.c.user_id == self.user_id)
        ).mappings().first()

    def load_excluded_companies(self) -> list[dict]:
        with self.engine.connect() as conn:
            row = self._profile_row(conn)
        if not row or row["excluded_companies"] is None:
            return []
        return list(row["excluded_companies"])

    def load_resume_hashes(self) -> dict[str, str]:
        with self.engine.connect() as conn:
            row = self._profile_row(conn)
        if not row or row["resume_hashes"] is None:
            return {}
        return dict(row["resume_hashes"])

    def save_profile(
        self, excluded: list[dict], hashes: dict[str, str], raw: str = ""
    ) -> None:
        with self.engine.begin() as conn:
            row = self._profile_row(conn)
            if row:
                conn.execute(
                    update(profile)
                    .where(profile.c.user_id == self.user_id)
                    .values(
                        excluded_companies=excluded,
                        resume_hashes=hashes,
                        raw_markdown=raw or None,
                    )
                )
            else:
                conn.execute(
                    insert(profile).values(
                        user_id=self.user_id,
                        excluded_companies=excluded,
                        resume_hashes=hashes,
                        raw_markdown=raw or None,
                    )
                )

    # ------------------------------------------------------------- резюме
    def _resume_record(self, row) -> dict:
        return {
            "role": row["role"] or "",
            "resume_hash": row["resume_hash"] or "",
            "keywords": row["keywords"] or {},
            "title": row["title"] or "",
            "visibility": row["visibility"] or "",
            "last_boosted_at": row["last_boosted_at"],
        }

    def load_resumes(self) -> dict[str, dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(resumes).where(resumes.c.user_id == self.user_id)
            ).mappings().all()
        return {r["slot"]: self._resume_record(r) for r in rows}

    def upsert_resume(
        self,
        slot: str,
        role: str | None = None,
        resume_hash: str | None = None,
        keywords: dict | None = None,
        title: str | None = None,
        visibility: str | None = None,
        last_boosted_at: datetime | None = None,
    ) -> dict:
        slot = slot.strip()
        pk = (resumes.c.user_id == self.user_id) & (resumes.c.slot == slot)
        with self.engine.begin() as conn:
            existing = conn.execute(select(resumes).where(pk)).mappings().first()
            if existing:
                updates: dict = {}
                if role:
                    updates["role"] = role
                if resume_hash:
                    updates["resume_hash"] = resume_hash
                if keywords:
                    updates["keywords"] = keywords
                if title:
                    updates["title"] = title
                if visibility is not None:
                    updates["visibility"] = visibility
                if last_boosted_at is not None:
                    updates["last_boosted_at"] = last_boosted_at
                if updates:
                    conn.execute(update(resumes).where(pk).values(**updates))
            else:
                conn.execute(
                    insert(resumes).values(
                        user_id=self.user_id,
                        slot=slot,
                        role=role,
                        resume_hash=resume_hash,
                        keywords=keywords,
                        title=title,
                        visibility=visibility,
                        last_boosted_at=last_boosted_at,
                    )
                )
        with self.engine.connect() as conn:
            row = conn.execute(select(resumes).where(pk)).mappings().first()
        return self._resume_record(row) if row else {}

    # ------------------------------------------------------------- история резюме
    def _history_record(self, row) -> dict:
        return {
            "id": row["id"],
            "slot": row["slot"] or "",
            "cycle": row["cycle"] or "",
            "changed": row["changed"] or "",
            "hypothesis": row["hypothesis"] or "",
            "impact": row["impact"] or "",
            "created_at": row["created_at"],
        }

    def load_resume_history(self, slot: str | None = None) -> list[dict]:
        """История правок резюме (по слоту или все), новые сверху."""
        q = select(resumes_history).where(resumes_history.c.user_id == self.user_id)
        if slot:
            q = q.where(resumes_history.c.slot == slot.strip().upper())
        with self.engine.connect() as conn:
            rows = conn.execute(
                q.order_by(
                    resumes_history.c.created_at.desc(), resumes_history.c.id.desc()
                )
            ).mappings().all()
        return [self._history_record(r) for r in rows]

    def append_resume_history(
        self,
        slot: str,
        cycle: str | None = None,
        changed: str = "",
        hypothesis: str = "",
        impact: str | None = None,
    ) -> dict:
        """Добавить запись в историю правок резюме; вернуть запись."""
        slot = slot.strip().upper()
        with self.engine.begin() as conn:
            res = conn.execute(
                insert(resumes_history).values(
                    user_id=self.user_id,
                    slot=slot,
                    cycle=cycle,
                    changed=changed,
                    hypothesis=hypothesis,
                    impact=impact,
                )
            )
            key = res.inserted_primary_key
            if key is None:
                raise ValueError("не удалось получить id записи истории резюме")
            new_id = int(key[0])
        with self.engine.connect() as conn:
            row = conn.execute(
                select(resumes_history).where(
                    (resumes_history.c.user_id == self.user_id)
                    & (resumes_history.c.id == new_id)
                )
            ).mappings().first()
        return self._history_record(row) if row else {}

    # ------------------------------------------------------------- настройки
    def load_user_settings(self) -> dict:
        """Настройки пользователя (вилка, ключевые слова триажа, источники)."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_settings).where(user_settings.c.user_id == self.user_id)
            ).mappings().first()
        if row is None:
            return {"salary_range": "", "triage_keywords": {}, "sources": {}}
        return {
            "salary_range": row["salary_range"] or "",
            "triage_keywords": row["triage_keywords"] or {},
            "sources": row["sources"] or {},
        }

    def save_user_settings(
        self,
        salary_range: str,
        triage_keywords: dict,
        sources: dict,
    ) -> dict:
        """Upsert настроек пользователя; вернуть сохранённые значения."""
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(user_settings).where(user_settings.c.user_id == self.user_id)
            ).mappings().first()
            if existing:
                conn.execute(
                    update(user_settings)
                    .where(user_settings.c.user_id == self.user_id)
                    .values(
                        salary_range=salary_range,
                        triage_keywords=triage_keywords,
                        sources=sources,
                    )
                )
            else:
                conn.execute(
                    insert(user_settings).values(
                        user_id=self.user_id,
                        salary_range=salary_range,
                        triage_keywords=triage_keywords,
                        sources=sources,
                    )
                )
        return self.load_user_settings()

    # ------------------------------------------------------------- LLM (BYO)
    def load_llm_settings(self) -> dict | None:
        """Per-user LLM-настройки (ключ в зашифрованном виде). None — не заданы."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_llm).where(user_llm.c.user_id == self.user_id)
            ).mappings().first()
        if row is None:
            return None
        return {
            "provider": row["provider"] or "openai",
            "base_url": row["base_url"],
            "model": row["model"],
            "api_key_encrypted": row["api_key_encrypted"],
        }

    def save_llm_settings(
        self,
        provider: str,
        base_url: str | None,
        model: str | None,
        api_key_encrypted: str | None,
    ) -> None:
        """Upsert настроек LLM (ключ уже зашифрован; None — очистить ключ)."""
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(user_llm).where(user_llm.c.user_id == self.user_id)
            ).mappings().first()
            if existing:
                conn.execute(
                    update(user_llm)
                    .where(user_llm.c.user_id == self.user_id)
                    .values(
                        provider=provider,
                        base_url=base_url,
                        model=model,
                        api_key_encrypted=api_key_encrypted,
                    )
                )
            else:
                conn.execute(
                    insert(user_llm).values(
                        user_id=self.user_id,
                        provider=provider,
                        base_url=base_url,
                        model=model,
                        api_key_encrypted=api_key_encrypted,
                    )
                )

    def clear_llm_settings(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(user_llm).where(user_llm.c.user_id == self.user_id))

    def load_llm_usage(self, d: date) -> int:
        """Токены, израсходованные пользователем за день (0, если нет записи)."""
        with self.engine.connect() as conn:
            tokens = conn.execute(
                select(llm_usage.c.tokens).where(
                    (llm_usage.c.user_id == self.user_id) & (llm_usage.c.date == d)
                )
            ).scalar_one_or_none()
        return int(tokens or 0)

    def add_llm_usage(self, d: date, tokens: int) -> int:
        """Прибавить токены к дневному счётчику; вернуть итог за день."""
        if tokens <= 0:
            return self.load_llm_usage(d)
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(llm_usage.c.tokens).where(
                    (llm_usage.c.user_id == self.user_id) & (llm_usage.c.date == d)
                )
            ).scalar_one_or_none()
            if existing is None:
                conn.execute(
                    insert(llm_usage).values(
                        user_id=self.user_id, date=d, tokens=tokens
                    )
                )
            else:
                conn.execute(
                    update(llm_usage)
                    .where(
                        (llm_usage.c.user_id == self.user_id)
                        & (llm_usage.c.date == d)
                    )
                    .values(tokens=int(existing) + tokens)
                )
        return self.load_llm_usage(d)

    # ------------------------------------------------------------- биллинг
    def load_subscription(self) -> dict | None:
        """Подписка пользователя (dict) или None, если ещё не создана."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(subscription).where(subscription.c.user_id == self.user_id)
            ).mappings().first()
        return dict(row) if row else None

    def save_subscription(self, sub: dict) -> None:
        """Upsert подписки (одна строка на user_id)."""
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(subscription.c.user_id).where(subscription.c.user_id == self.user_id)
            ).scalar_one_or_none()
            values = dict(
                tier=sub.get("tier") or "trial",
                trial_started_at=sub.get("trial_started_at"),
                trial_ends_at=sub.get("trial_ends_at"),
                pro_started_at=sub.get("pro_started_at"),
                pro_renews_at=sub.get("pro_renews_at"),
                status=sub.get("status") or "active",
            )
            if existing is None:
                conn.execute(insert(subscription).values(user_id=self.user_id, **values))
            else:
                conn.execute(
                    update(subscription)
                    .where(subscription.c.user_id == self.user_id)
                    .values(**values)
                )

    # --- баланс токенов LLM (этап 9, инкремент 2) ---
    def load_token_balance(self) -> int:
        """Баланс токенов LLM пользователя (0, если нет записи)."""
        with self.engine.connect() as conn:
            tokens = conn.execute(
                select(token_balance.c.tokens).where(
                    token_balance.c.user_id == self.user_id
                )
            ).scalar_one_or_none()
        return int(tokens or 0)

    def add_tokens(self, n: int) -> int:
        """Начислить токены на баланс; вернуть новый остаток."""
        if n <= 0:
            return self.load_token_balance()
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(token_balance.c.tokens).where(
                    token_balance.c.user_id == self.user_id
                )
            ).scalar_one_or_none()
            if existing is None:
                conn.execute(
                    insert(token_balance).values(user_id=self.user_id, tokens=n)
                )
            else:
                conn.execute(
                    update(token_balance)
                    .where(token_balance.c.user_id == self.user_id)
                    .values(tokens=int(existing) + n)
                )
        return self.load_token_balance()

    def deduct_tokens(self, n: int) -> int:
        """Списать токены с баланса (floor 0); вернуть новый остаток."""
        if n <= 0:
            return self.load_token_balance()
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(token_balance.c.tokens).where(
                    token_balance.c.user_id == self.user_id
                )
            ).scalar_one_or_none()
            new = max(0, int(existing or 0) - n)
            if existing is None:
                conn.execute(
                    insert(token_balance).values(user_id=self.user_id, tokens=new)
                )
            else:
                conn.execute(
                    update(token_balance)
                    .where(token_balance.c.user_id == self.user_id)
                    .values(tokens=new)
                )
        return self.load_token_balance()

    # --- обработанные платежи (этап 9, инкремент 3): дедуп webhook ---
    def is_payment_processed(self, payment_id: str) -> bool:
        """Обработан ли платёж (по payment_id) — идемпотентность webhook."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(processed_payments.c.payment_id).where(
                    processed_payments.c.payment_id == payment_id
                )
            ).scalar_one_or_none()
        return row is not None

    def mark_payment_processed(self, payment_id: str, purpose: str) -> None:
        """Отметить платёж обработанным (no-op, если уже отмечен)."""
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(processed_payments.c.payment_id).where(
                    processed_payments.c.payment_id == payment_id
                )
            ).scalar_one_or_none()
            if existing is None:
                conn.execute(
                    insert(processed_payments).values(
                        payment_id=payment_id, user_id=self.user_id, purpose=purpose
                    )
                )

    # --- фискальные чеки (этап 9, инкремент 5): 54-ФЗ, дедуп по payment_id ---
    def load_receipt(self, payment_id: str) -> dict | None:
        """Чек по payment_id (dict полей таблицы) или None."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(receipts).where(receipts.c.payment_id == payment_id)
            ).mappings().first()
        return dict(row) if row else None

    def save_receipt(self, payment_id: str, data: dict) -> None:
        """Upsert чека (одна строка на payment_id; полный набор полей)."""
        values = {
            "receipt_id": data.get("receipt_id"),
            "status": data.get("status") or "pending",
            "fiscal_number": data.get("fiscal_number"),
            "fiscal_date": data.get("fiscal_date"),
            "iin": data.get("iin"),
            "fpr": data.get("fpr"),
            "error": data.get("error"),
        }
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(receipts.c.payment_id).where(
                    receipts.c.payment_id == payment_id
                )
            ).scalar_one_or_none()
            if existing is None:
                conn.execute(
                    insert(receipts).values(
                        payment_id=payment_id, user_id=self.user_id, **values
                    )
                )
            else:
                conn.execute(
                    update(receipts)
                    .where(receipts.c.payment_id == payment_id)
                    .values(**values)
                )

    def count_resumes(self) -> int:
        """Число слотов резюме пользователя."""
        with self.engine.connect() as conn:
            n = conn.execute(
                select(func.count()).select_from(resumes).where(resumes.c.user_id == self.user_id)
            ).scalar_one()
        return int(n or 0)

    def count_cycles(self) -> int:
        """Число циклов пользователя."""
        with self.engine.connect() as conn:
            n = conn.execute(
                select(func.count()).select_from(cycles).where(cycles.c.user_id == self.user_id)
            ).scalar_one()
        return int(n or 0)

    def count_applications(self) -> int:
        """Число откликов пользователя."""
        with self.engine.connect() as conn:
            n = conn.execute(
                select(func.count())
                .select_from(applications)
                .where(applications.c.user_id == self.user_id)
            ).scalar_one()
        return int(n or 0)

    def total_llm_tokens(self) -> int:
        """Суммарные токены LLM за всё время (0, если нет записей)."""
        with self.engine.connect() as conn:
            total = conn.execute(
                select(func.sum(llm_usage.c.tokens)).where(llm_usage.c.user_id == self.user_id)
            ).scalar_one_or_none()
        return int(total or 0)

    def usage_summary(self) -> dict:
        """Сводка метринга для /billing/usage."""
        return {
            "resumes": self.count_resumes(),
            "cycles": self.count_cycles(),
            "applications": self.count_applications(),
            "llm_tokens": self.total_llm_tokens(),
            "token_balance": self.load_token_balance(),
        }

    # ------------------------------------------------------------- утилиты
    @staticmethod
    def _nonempty_updates(
        row: dict,
        mapping: dict[str, str],
        date_fields: frozenset[str],
        int_fields: frozenset[str] = frozenset(),
    ) -> dict:
        """Значения для UPDATE: только непустые (пустые не затирают существующие)."""
        updates: dict = {}
        for rf, sc in mapping.items():
            if rf in int_fields:
                iv = _int_or_none(row.get(rf))
                if iv is not None:
                    updates[sc] = iv
                continue
            v = (row.get(rf) or "").strip()
            if not v:
                continue
            updates[sc] = parse_date(v) if rf in date_fields else v
        return updates
