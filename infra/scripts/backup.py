#!/usr/bin/env python3
"""Бэкап и восстановление (DR): Postgres + профиль браузера.

Запуск:
  python3 infra/scripts/backup.py backup --out /var/backups/hh [--keep 7]
  python3 infra/scripts/backup.py restore --from /var/backups/hh/backup-... [--components postgres,browser]
  python3 infra/scripts/backup.py verify --from /var/backups/hh/backup-...

Env: POSTGRES_HOST/PORT/USER/PASSWORD/DB, BROWSER_PROFILE_DIR,
BACKUP_PG_CONTAINER (контейнер postgres для docker-режима).
Режим Postgres: direct (pg_dump в PATH) или docker (docker exec <контейнер>).
"""
import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.backup import (  # noqa: E402
    COMPONENT_BROWSER,
    COMPONENT_POSTGRES,
    DEFAULT_PG_CONTAINER,
    BackupError,
    PgTarget,
    create_backup,
    prune_old,
    read_manifest,
    restore_backup,
    verify_backup,
)


def _pg_target(args: argparse.Namespace) -> PgTarget:
    container = getattr(args, "docker_container", None) or os.environ.get("BACKUP_PG_CONTAINER")
    if container is None and shutil.which("pg_dump") is None:
        # pg_dump на хосте нет — по умолчанию docker-режим с контейнером локального стека
        container = DEFAULT_PG_CONTAINER
    return PgTarget(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ.get("POSTGRES_USER", "jobhunter"),
        password=os.environ.get("POSTGRES_PASSWORD", ""),
        database=os.environ.get("POSTGRES_DB", "jobhunter"),
        container=container,
    )


def _browser_dir(args: argparse.Namespace) -> Path:
    if getattr(args, "browser_dir", None) is not None:
        return args.browser_dir
    return Path(os.environ.get("BROWSER_PROFILE_DIR", str(Path.home() / ".pw-mcp-profile")))


def _parse_components(value: str | None) -> tuple[str, ...] | None:
    if not value:
        return None
    return tuple(c.strip() for c in value.split(",") if c.strip())


def cmd_backup(args: argparse.Namespace) -> int:
    components = _parse_components(args.components) or (COMPONENT_POSTGRES, COMPONENT_BROWSER)
    target = _pg_target(args) if COMPONENT_POSTGRES in components else None
    browser_dir = _browser_dir(args) if COMPONENT_BROWSER in components else None
    backup_dir = create_backup(args.out, target=target, browser_dir=browser_dir)
    if args.keep and args.keep > 0:
        for removed in prune_old(args.out, args.keep):
            print(f"удалён старый бэкап: {removed}", file=sys.stderr)
    manifest = read_manifest(backup_dir)
    print(f"бэкап: {backup_dir}")
    for name, info in manifest.components.items():
        print(f"  {name}: {info.file} ({info.size} байт, sha256 {info.sha256[:12]}…)")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    components = _parse_components(args.components)
    target = _pg_target(args)
    browser_dir = _browser_dir(args)
    restore_backup(
        args.from_dir,
        target=target,
        browser_dir=browser_dir,
        components=components,
    )
    print(f"восстановлено из {args.from_dir}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    problems = verify_backup(args.from_dir)
    if problems:
        for problem in problems:
            print(f"ОШИБКА: {problem}", file=sys.stderr)
        return 1
    manifest = read_manifest(args.from_dir)
    print(f"OK: {args.from_dir} (создан {manifest.created_at}, db={manifest.database or '-'})")
    for name in manifest.components:
        print(f"  {name}: целостность подтверждена")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="создать бэкап")
    p_backup.add_argument("--out", type=Path, required=True, help="корневой каталог бэкапов")
    p_backup.add_argument("--keep", type=int, default=0, help="хранить последние N бэкапов (0 = не чистить)")
    p_backup.add_argument("--components", default="postgres,browser", help="компоненты: postgres,browser")
    p_backup.add_argument("--docker-container", default=None, help="контейнер postgres (docker-режим)")
    p_backup.set_defaults(func=cmd_backup)

    p_restore = sub.add_parser("restore", help="восстановить из бэкапа")
    p_restore.add_argument("--from", dest="from_dir", type=Path, required=True, help="каталог бэкапа")
    p_restore.add_argument("--components", default=None, help="компоненты (по умолчанию — все из manifest)")
    p_restore.add_argument("--browser-dir", type=Path, default=None, help="целевой каталог профиля браузера")
    p_restore.add_argument("--docker-container", default=None, help="контейнер postgres (docker-режим)")
    p_restore.set_defaults(func=cmd_restore)

    p_verify = sub.add_parser("verify", help="проверить целостность бэкапа (sha256)")
    p_verify.add_argument("--from", dest="from_dir", type=Path, required=True, help="каталог бэкапа")
    p_verify.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    try:
        return args.func(args)
    except BackupError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
