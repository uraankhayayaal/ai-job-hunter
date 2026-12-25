"""Бэкап и восстановление (DR): Postgres (pg_dump/pg_restore) + профиль браузера (tar.gz).

Компоненты бэкапа:
- postgres: `pg_dump -Fc` (custom format) всей базы данных;
- browser: tar.gz профиля браузера (сессия hh.ru, cookie).

Каталог бэкапа: `<out>/backup-YYYYmmdd-HHMMSS/{postgres.dump, browser.tar.gz, manifest.json}`.
Содержит персональные данные → каталог 0700, файлы 0600.

Восстановление: верификация (manifest + sha256) → создать БД при отсутствии +
`pg_restore --clean --if-exists`; профиль браузера — распаковать в целевой каталог.

Инструменты Postgres (pg_dump/pg_restore/psql) вызываются в двух режимах:
- direct: бинарники в PATH (пароль через PGPASSWORD);
- docker: `docker exec -i <container> ...` внутри postgres-контейнера
  (внутри контейнера сервер всегда на localhost:5432).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
COMPONENT_POSTGRES = "postgres"
COMPONENT_BROWSER = "browser"
BACKUP_DIR_PREFIX = "backup-"
DEFAULT_PG_CONTAINER = "ai-job-hunter-postgres-1"
PG_COMMAND_TIMEOUT_S = 600.0

logger = logging.getLogger(__name__)


class BackupError(RuntimeError):
    """Ошибка бэкапа/восстановления/верификации."""


# ------------------------------------------------------------------ структуры


@dataclass(frozen=True)
class ComponentInfo:
    file: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Manifest:
    version: int
    created_at: str
    database: str
    components: dict[str, ComponentInfo]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "database": self.database,
            "components": {
                name: dataclasses.asdict(info) for name, info in self.components.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Manifest:
        return cls(
            version=int(data["version"]),
            created_at=str(data["created_at"]),
            database=str(data["database"]),
            components={
                name: ComponentInfo(
                    file=str(info["file"]),
                    sha256=str(info["sha256"]),
                    size=int(info["size"]),
                )
                for name, info in data["components"].items()
            },
        )


@dataclass(frozen=True)
class PgTarget:
    """Цель Postgres. container=None → direct-режим (инструменты в PATH)."""

    host: str
    port: int
    user: str
    password: str
    database: str
    container: str | None = None

    @property
    def is_docker(self) -> bool:
        return self.container is not None

    def _endpoint(self) -> tuple[str, int]:
        # docker-режим: внутри контейнера сервер всегда на localhost:5432
        return ("localhost", 5432) if self.is_docker else (self.host, self.port)


@dataclass(frozen=True)
class PgResult:
    stdout: str
    stderr: str
    returncode: int


# ------------------------------------------------------------------ утилиты


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def backup_dir_name(created_at: str) -> str:
    """2026-12-25T12:00:00Z → backup-20261225-120000 (лексикосортируемо = хронологично)."""
    compact = created_at.replace("-", "").replace(":", "").replace("T", "-").replace("Z", "")
    return f"{BACKUP_DIR_PREFIX}{compact}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sq(value: str) -> str:
    """Строковый литерал SQL (экранирование одинарных кавычек)."""
    return "'" + value.replace("'", "''") + "'"


def _qi(ident: str) -> str:
    """Идентификатор SQL (двойные кавычки)."""
    return '"' + ident.replace('"', '""') + '"'


# ------------------------------------------------------------------ manifest


def write_manifest(backup_dir: Path, manifest: Manifest) -> None:
    (backup_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def read_manifest(backup_dir: Path) -> Manifest:
    path = backup_dir / MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError(f"manifest: не читается ({exc})") from exc
    try:
        return Manifest.from_dict(data)
    except (KeyError, TypeError, ValueError) as exc:
        raise BackupError(f"manifest: неверная структура ({exc})") from exc


def verify_backup(backup_dir: Path) -> list[str]:
    """Проверка целостности: manifest + наличие файлов + размеры + sha256. [] = OK."""
    try:
        manifest = read_manifest(backup_dir)
    except BackupError as exc:
        return [str(exc)]
    problems: list[str] = []
    for name, info in manifest.components.items():
        path = backup_dir / info.file
        if not path.is_file():
            problems.append(f"{name}: файл не найден: {info.file}")
            continue
        size = path.stat().st_size
        if size != info.size:
            problems.append(f"{name}: размер {size} != {info.size}")
            continue
        if sha256_file(path) != info.sha256:
            problems.append(f"{name}: sha256 не совпадает")
    return problems


def prune_old(out_root: Path, keep: int) -> list[Path]:
    """Удалить старые каталоги бэкапов (старые, чем последние `keep`). Возвращает удалённые."""
    if keep <= 0 or not out_root.is_dir():
        return []
    dirs = sorted(
        (p for p in out_root.iterdir() if p.is_dir() and p.name.startswith(BACKUP_DIR_PREFIX)),
        key=lambda p: p.name,
    )
    removed: list[Path] = []
    for path in dirs[: max(len(dirs) - keep, 0)]:
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path)
    return removed


# ------------------------------------------------------------------ tar (browser)


def pack_dir(src_dir: Path, out_file: Path) -> None:
    """tar.gz содержимого каталога (плоско, относительные пути; детерминированно — по имени)."""
    if not src_dir.is_dir():
        raise BackupError(f"browser: каталог не найден: {src_dir}")
    with tarfile.open(out_file, "w:gz") as tar:
        for path in sorted(src_dir.rglob("*")):
            tar.add(path, arcname=path.relative_to(src_dir).as_posix(), recursive=False)


def unpack_dir(tar_file: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_file, "r:gz") as tar:
        tar.extractall(target_dir, filter=tarfile.data_filter)


# ------------------------------------------------------------------ postgres


def _docker_prefix(target: PgTarget) -> list[str]:
    assert target.container is not None
    return ["docker", "exec", "-i", "-e", f"PGPASSWORD={target.password}", target.container]


def _redact(cmd: list[str], password: str) -> list[str]:
    if not password:
        return cmd
    return [part.replace(password, "***") for part in cmd]


def pg_dump_cmd(target: PgTarget) -> list[str]:
    host, port = target._endpoint()
    cmd = ["pg_dump", "-h", host, "-p", str(port), "-U", target.user, "-d", target.database, "-Fc"]
    if target.is_docker:
        cmd = _docker_prefix(target) + cmd
    return cmd


def pg_restore_cmd(target: PgTarget) -> list[str]:
    host, port = target._endpoint()
    cmd = [
        "pg_restore",
        "-h", host,
        "-p", str(port),
        "-U", target.user,
        "-d", target.database,
        "--clean",
        "--if-exists",
    ]
    if target.is_docker:
        cmd = _docker_prefix(target) + cmd
    return cmd


def psql_cmd(target: PgTarget, sql: str, *, database: str) -> list[str]:
    host, port = target._endpoint()
    cmd = [
        "psql",
        "-h", host,
        "-p", str(port),
        "-U", target.user,
        "-d", database,
        "-v", "ON_ERROR_STOP=1",
        "-tAc", sql,
    ]
    if target.is_docker:
        cmd = _docker_prefix(target) + cmd
    return cmd


def run_pg(
    target: PgTarget,
    cmd: list[str],
    *,
    input_file: Path | None = None,
    output_file: Path | None = None,
) -> PgResult:
    """Запустить pg-команду (direct или docker). Не бросает исключение — смотреть returncode."""
    env = dict(os.environ)
    env["PGPASSWORD"] = target.password
    stdin = input_file.open("rb") if input_file is not None else None
    out_fh = output_file.open("wb") if output_file is not None else None
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdin=stdin,
            stdout=out_fh if out_fh is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=PG_COMMAND_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError(f"команда не выполнена: {_redact(cmd, target.password)}: {exc}") from exc
    finally:
        if stdin is not None:
            stdin.close()
        if out_fh is not None:
            out_fh.close()
    out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    err = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else ""
    return PgResult(stdout=out, stderr=err, returncode=proc.returncode)


def psql_query(target: PgTarget, sql: str, *, database: str | None = None) -> str:
    """psql -tAc: вернуть stdout (обрезанный). По умолчанию — в target.database. Сбой → BackupError."""
    res = run_pg(target, psql_cmd(target, sql, database=database or target.database))
    if res.returncode != 0:
        raise BackupError(f"psql (exit {res.returncode}): {res.stderr.strip()}")
    return res.stdout.strip()


def database_exists(target: PgTarget) -> bool:
    sql = f"SELECT 1 FROM pg_database WHERE datname = {_sq(target.database)}"
    return psql_query(target, sql, database="postgres") == "1"


def ensure_database(target: PgTarget) -> None:
    """Создать БД, если её нет (CREATE DATABASE IF NOT EXISTS в PostgreSQL нет)."""
    if database_exists(target):
        return
    psql_query(target, f"CREATE DATABASE {_qi(target.database)}", database="postgres")


def backup_postgres(target: PgTarget, dump_file: Path) -> None:
    """pg_dump -Fc → dump_file."""
    res = run_pg(target, pg_dump_cmd(target), output_file=dump_file)
    if res.returncode != 0:
        raise BackupError(f"pg_dump (exit {res.returncode}): {res.stderr.strip()}")
    if not dump_file.is_file() or dump_file.stat().st_size == 0:
        raise BackupError("pg_dump: пустой файл дампа")


def restore_postgres(target: PgTarget, dump_file: Path) -> None:
    """Создать БД при отсутствии + pg_restore --clean --if-exists из dump_file."""
    ensure_database(target)
    res = run_pg(target, pg_restore_cmd(target), input_file=dump_file)
    if res.returncode == 0:
        return
    # pg_restore: exit 1 = часть шагов завершилась предупреждениями (без ERROR — терпимо)
    if res.returncode == 1 and "ERROR:" not in res.stderr:
        logger.warning("pg_restore: предупреждения (exit 1): %s", res.stderr.strip())
        return
    raise BackupError(f"pg_restore (exit {res.returncode}): {res.stderr.strip()}")


# ------------------------------------------------------------------ бэкап/восстановление


def _component_info(path: Path) -> ComponentInfo:
    return ComponentInfo(file=path.name, sha256=sha256_file(path), size=path.stat().st_size)


def create_backup(
    out_root: Path,
    *,
    target: PgTarget | None = None,
    browser_dir: Path | None = None,
    created_at: str | None = None,
) -> Path:
    """Создать каталог бэкапа (postgres.dump и/или browser.tar.gz + manifest). Возвращает путь.

    Атомарно: при сбое на любом шаге частичный каталог удаляется.
    """
    if target is None and browser_dir is None:
        raise BackupError("нужен хотя бы один компонент (target и/или browser_dir)")
    created_at = created_at or utc_now_iso()
    backup_dir = out_root / backup_dir_name(created_at)
    if backup_dir.exists():
        raise BackupError(f"каталог бэкапа уже существует: {backup_dir}")
    backup_dir.mkdir(parents=True)
    os.chmod(backup_dir, 0o700)
    components: dict[str, ComponentInfo] = {}
    database = ""
    try:
        if target is not None:
            dump = backup_dir / "postgres.dump"
            backup_postgres(target, dump)
            components[COMPONENT_POSTGRES] = _component_info(dump)
            database = target.database
        if browser_dir is not None:
            tar_file = backup_dir / "browser.tar.gz"
            pack_dir(browser_dir, tar_file)
            components[COMPONENT_BROWSER] = _component_info(tar_file)
        manifest = Manifest(
            version=MANIFEST_VERSION,
            created_at=created_at,
            database=database,
            components=components,
        )
        write_manifest(backup_dir, manifest)
        for info in components.values():
            os.chmod(backup_dir / info.file, 0o600)
        os.chmod(backup_dir / MANIFEST_NAME, 0o600)
    except Exception:
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    return backup_dir


def restore_backup(
    backup_dir: Path,
    *,
    target: PgTarget | None = None,
    browser_dir: Path | None = None,
    components: tuple[str, ...] | None = None,
) -> None:
    """Верифицировать бэкап и восстановить компоненты (по умолчанию — все из manifest)."""
    problems = verify_backup(backup_dir)
    if problems:
        raise BackupError("верификация бэкапа не пройдена: " + "; ".join(problems))
    manifest = read_manifest(backup_dir)
    if components is None:
        components = tuple(manifest.components)
    for name in components:
        if name not in (COMPONENT_POSTGRES, COMPONENT_BROWSER):
            raise BackupError(f"неизвестный компонент: {name}")
        if name not in manifest.components:
            raise BackupError(f"компонент {name} отсутствует в бэкапе")
        if name == COMPONENT_POSTGRES:
            if target is None:
                raise BackupError("postgres: не задана цель восстановления (target)")
            restore_postgres(target, backup_dir / manifest.components[name].file)
        elif name == COMPONENT_BROWSER:
            if browser_dir is None:
                raise BackupError("browser: не задан целевой каталог (browser_dir)")
            unpack_dir(backup_dir / manifest.components[name].file, browser_dir)
        else:
            raise BackupError(f"неизвестный компонент: {name}")
