#!/usr/bin/env python3
"""Deprecated: логика перенесена в core/guard_check.py.

Тонкий алиас для личного пайплайна (docs/process.md): только forward на
core.guard_check.main(). Не редактировать — правки в core/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.guard_check import main


if __name__ == "__main__":
    sys.exit(main())
