"""Pytest-конфиг: переменные окружения для тестов (fallback, если env не задан)."""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

os.environ.setdefault("ENV", "test")
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PORT", "5432")
os.environ.setdefault("POSTGRES_USER", "jobhunter")
os.environ.setdefault("POSTGRES_PASSWORD", "jobhunter")
os.environ.setdefault("POSTGRES_DB", "jobhunter_test")
os.environ.setdefault("REDIS_HOST", "localhost")
os.environ.setdefault("REDIS_PORT", "6379")
os.environ.setdefault("JWT_SECRET", "ci-test-secret-not-for-prod")
os.environ.setdefault("FERNET_KEY", "ZsJwz1Kcdm4Os_yXGWc-kEqJO2vwH4-sqJOG1v6WuNM=")
