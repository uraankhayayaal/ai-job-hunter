#!/usr/bin/env python3
"""Deprecated: логика перенесена в core/extract_skills.py.

Тонкий алиас для личного пайплайна (docs/process.md): только forward на
core.extract_skills.main(). Не редактировать — правки в core/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.extract_skills import main


if __name__ == "__main__":
    sys.exit(main())
