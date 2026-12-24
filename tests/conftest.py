"""Pytest-конфиг: переменные окружения для тестов + общие фикстуры."""
import os
from pathlib import Path

import pytest

from core.workspace import Workspace

REPO_ROOT = Path(__file__).resolve().parents[1]

os.environ.setdefault("ENV", "test")
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PORT", "5432")
os.environ.setdefault("POSTGRES_USER", "jobhunter")
os.environ.setdefault("POSTGRES_PASSWORD", "jobhunter")
os.environ.setdefault("POSTGRES_DB", "jobhunter_test")
os.environ.setdefault("REDIS_HOST", "localhost")
os.environ.setdefault("REDIS_PORT", "6379")
os.environ.setdefault("JWT_SECRET", "ci-test-secret-not-for-prod-0000")
os.environ.setdefault("FERNET_KEY", "ZsJwz1Kcdm4Os_yXGWc-kEqJO2vwH4-sqJOG1v6WuNM=")


# ------------------------------------------------------------------ фикстуры
@pytest.fixture
def csv_ws(tmp_path):
    """Workspace в CSV-режиме на tmp_path (пустые CSV с заголовками)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "vacancies.csv").write_text(
        "id,резюме,найдено,исследовано,компания,вакансия,url,вилка,формат,"
        "релевантность,fit_score,важное,треб_общие,треб_ключевые,треб_нишевые,"
        "статус,топ10,отклик,повтор_не_ранее,примечания\n",
        encoding="utf-8",
    )
    (data_dir / "applications.csv").write_text(
        "вакансия_id,резюме,дата,компания,вакансия,гипотеза,кастомизация,статус,примечания\n",
        encoding="utf-8",
    )
    (data_dir / "vacancies_research.csv").write_text(
        "дата,id,резюме,компания,вакансия,треб_общие,треб_ключевые,треб_нишевые,"
        "вилка,формат,релевантность,топ10\n",
        encoding="utf-8",
    )
    return Workspace(user_id=1, root=tmp_path, data_dir=data_dir)


@pytest.fixture
def csv_storage(csv_ws):
    return csv_ws.storage
