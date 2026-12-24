#!/usr/bin/env python3
"""Генерация секретов для .env: JWT_SECRET, FERNET_KEY, POSTGRES_PASSWORD.

Запуск:
  python3 infra/scripts/gen_secrets.py            # печатает строки для .env
  python3 infra/scripts/gen_secrets.py --file .env.dev   # дописывает/перезаписывает секреты в файл
"""
import argparse
import re
import secrets
import sys
from pathlib import Path

from cryptography.fernet import Fernet


def generate() -> dict[str, str]:
    return {
        "JWT_SECRET": secrets.token_hex(32),
        "FERNET_KEY": Fernet.generate_key().decode(),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
    }


def apply_to_file(path: Path, values: dict[str, str]) -> None:
    text = path.read_text() if path.exists() else ""
    for key, value in values.items():
        pattern = rf"^{key}=.*$"
        line = f"{key}={value}"
        if re.search(pattern, text, flags=re.MULTILINE):
            text = re.sub(pattern, line, text, flags=re.MULTILINE)
        else:
            text = f"{text}\n{line}\n" if text else f"{line}\n"
    path.write_text(text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--file", type=Path, help="дописать секреты в env-файл")
    args = ap.parse_args()

    values = generate()
    for key, value in values.items():
        print(f"{key}={value}")
    if args.file:
        apply_to_file(args.file, values)
        print(f"# записано в {args.file}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
