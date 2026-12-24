#!/usr/bin/env python3
"""Deprecated: логика перенесена в core/triage_vacancies.py.

Тонкий алиас для личного пайплайна (docs/process.md): только forward на
core.triage_vacancies.main(). Не редактировать — правки в core/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.triage_vacancies import main


if __name__ == "__main__":
    sys.exit(main())
