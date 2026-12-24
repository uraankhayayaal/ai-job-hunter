"""Обёртки legacy-тестов scripts/test_*.py для pytest.

Legacy-скрипты — standalone (main() + exit code); до этапа 2 они остаются
источником истины, здесь только запускаем их как subprocess и проверяем exit 0.
"""
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"

LEGACY_TESTS = [
    "test_storage.py",
    "test_hh_text.py",
    "test_fetch_hh.py",
    "test_triage.py",
    "test_triage_llm.py",
    "test_sync_negotiations.py",
    "test_record_apply.py",
    "test_pipeline.py",
    "test_merge_classified.py",
]


@pytest.mark.parametrize("script", LEGACY_TESTS)
def test_legacy_script(script: str) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / script)],
        capture_output=True,
        text=True,
        timeout=300,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"{script} завершился с кодом {result.returncode}:\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
