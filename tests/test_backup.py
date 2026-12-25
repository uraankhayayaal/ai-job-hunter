"""Тесты core.backup: manifest/verify/prune/tar + команды pg (argv) + интеграция Postgres."""
from __future__ import annotations

import contextlib
import dataclasses
import os
import shutil
import uuid
from pathlib import Path

import pytest

from core.backup import (
    COMPONENT_BROWSER,
    COMPONENT_POSTGRES,
    DEFAULT_PG_CONTAINER,
    MANIFEST_VERSION,
    BackupError,
    ComponentInfo,
    Manifest,
    PgTarget,
    backup_dir_name,
    backup_postgres,
    create_backup,
    database_exists,
    pack_dir,
    pg_dump_cmd,
    pg_restore_cmd,
    prune_old,
    psql_cmd,
    psql_query,
    read_manifest,
    restore_backup,
    restore_postgres,
    sha256_file,
    unpack_dir,
    verify_backup,
    write_manifest,
)

# ------------------------------------------------------------------ фикстуры


def _make_profile(root: Path) -> Path:
    profile = root / "profile"
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "Cookies").write_bytes(b"\x00\x01binary-data")
    (profile / "Default" / "prefs.json").write_text('{"locale": "ru"}', encoding="utf-8")
    (profile / "Local State").write_text("содержимое-юникод\n", encoding="utf-8")
    (profile / "empty-dir").mkdir()
    return profile


def _tree(base: Path) -> tuple[set[str], dict[str, bytes]]:
    files = {p.relative_to(base).as_posix(): p.read_bytes() for p in base.rglob("*") if p.is_file()}
    dirs = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_dir()}
    return dirs, files


def _build_backup(
    backup_dir: Path,
    *,
    postgres: bytes = b"dump-bytes",
    browser: bytes = b"tar-bytes",
) -> Manifest:
    (backup_dir / "postgres.dump").write_bytes(postgres)
    (backup_dir / "browser.tar.gz").write_bytes(browser)
    manifest = Manifest(
        version=MANIFEST_VERSION,
        created_at="2026-12-25T12:00:00Z",
        database="jobhunter",
        components={
            COMPONENT_POSTGRES: ComponentInfo(
                file="postgres.dump",
                sha256=sha256_file(backup_dir / "postgres.dump"),
                size=len(postgres),
            ),
            COMPONENT_BROWSER: ComponentInfo(
                file="browser.tar.gz",
                sha256=sha256_file(backup_dir / "browser.tar.gz"),
                size=len(browser),
            ),
        },
    )
    write_manifest(backup_dir, manifest)
    return manifest


# ------------------------------------------------------------------ unit: tar


def test_pack_unpack_roundtrip(tmp_path: Path) -> None:
    profile = _make_profile(tmp_path / "src")
    tar_file = tmp_path / "out.tar.gz"
    pack_dir(profile, tar_file)
    assert tar_file.is_file() and tar_file.stat().st_size > 0
    restored = tmp_path / "restored"
    unpack_dir(tar_file, restored)
    assert _tree(profile) == _tree(restored)


def test_pack_dir_missing_source(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="каталог не найден"):
        pack_dir(tmp_path / "nope", tmp_path / "out.tar.gz")


# ------------------------------------------------------------------ unit: manifest


def test_manifest_roundtrip(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    manifest = _build_backup(backup_dir)
    loaded = read_manifest(backup_dir)
    assert loaded == manifest
    assert loaded.components[COMPONENT_POSTGRES].file == "postgres.dump"


def test_read_manifest_missing(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="manifest"):
        read_manifest(tmp_path)


def test_read_manifest_bad_structure(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text('{"version": 1}', encoding="utf-8")
    with pytest.raises(BackupError, match="структура"):
        read_manifest(tmp_path)


# ------------------------------------------------------------------ unit: verify


def test_verify_ok(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    _build_backup(backup_dir)
    assert verify_backup(backup_dir) == []


def test_verify_corrupted(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    _build_backup(backup_dir)
    # та же длина (10 байт), чтобы сработала именно sha256-проверка, а не размер
    (backup_dir / "postgres.dump").write_bytes(b"CORRUPTED!")
    problems = verify_backup(backup_dir)
    assert len(problems) == 1
    assert "sha256" in problems[0]
    assert COMPONENT_POSTGRES in problems[0]


def test_verify_missing_file(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    _build_backup(backup_dir)
    (backup_dir / "browser.tar.gz").unlink()
    problems = verify_backup(backup_dir)
    assert any(COMPONENT_BROWSER in p and "не найден" in p for p in problems)


def test_verify_missing_manifest(tmp_path: Path) -> None:
    problems = verify_backup(tmp_path)
    assert problems and "manifest" in problems[0]


# ------------------------------------------------------------------ unit: prune/имена


def test_backup_dir_name() -> None:
    assert backup_dir_name("2026-12-25T12:00:00Z") == "backup-20261225-120000"


def test_prune_old(tmp_path: Path) -> None:
    out = tmp_path / "backups"
    for name in ("backup-20261201-000000", "backup-20261202-000000", "backup-20261203-000000"):
        (out / name).mkdir(parents=True)
    (out / "not-a-backup").mkdir()
    removed = prune_old(out, keep=2)
    assert [p.name for p in removed] == ["backup-20261201-000000"]
    assert sorted(p.name for p in out.iterdir()) == [
        "backup-20261202-000000",
        "backup-20261203-000000",
        "not-a-backup",
    ]
    assert prune_old(out, keep=0) == []


# ------------------------------------------------------------------ unit: create/restore


def test_create_backup_browser_only_and_restore(tmp_path: Path) -> None:
    profile = _make_profile(tmp_path / "src")
    out_root = tmp_path / "backups"
    backup_dir = create_backup(out_root, browser_dir=profile, created_at="2026-12-25T12:00:00Z")
    assert backup_dir == out_root / "backup-20261225-120000"
    assert verify_backup(backup_dir) == []
    manifest = read_manifest(backup_dir)
    assert set(manifest.components) == {COMPONENT_BROWSER}
    assert manifest.database == ""
    assert oct(backup_dir.stat().st_mode & 0o777) == "0o700"
    restored = tmp_path / "restored-profile"
    restore_backup(backup_dir, browser_dir=restored)
    assert _tree(profile) == _tree(restored)


def test_create_backup_requires_component(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="хотя бы один компонент"):
        create_backup(tmp_path / "backups")


def test_create_backup_atomic_on_failure(tmp_path: Path) -> None:
    bad_target = PgTarget(
        host="localhost",
        port=5432,
        user="u",
        password="p",
        database="db",
        container="no-such-container",
    )
    out_root = tmp_path / "backups"
    with pytest.raises(BackupError):
        create_backup(out_root, target=bad_target, created_at="2026-12-25T12:00:00Z")
    assert not (out_root / "backup-20261225-120000").exists()


def test_restore_fails_on_corrupted(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    _build_backup(backup_dir)
    (backup_dir / "postgres.dump").write_bytes(b"corrupted")
    with pytest.raises(BackupError, match="верификация"):
        restore_backup(backup_dir, browser_dir=tmp_path / "x")


def test_restore_unknown_component(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    _build_backup(backup_dir)
    with pytest.raises(BackupError, match="неизвестный компонент"):
        restore_backup(backup_dir, components=("unknown",))


def test_restore_component_not_in_manifest(tmp_path: Path) -> None:
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    (backup_dir / "browser.tar.gz").write_bytes(b"tar-bytes")
    write_manifest(
        backup_dir,
        Manifest(
            version=MANIFEST_VERSION,
            created_at="2026-12-25T12:00:00Z",
            database="",
            components={
                COMPONENT_BROWSER: ComponentInfo(
                    file="browser.tar.gz",
                    sha256=sha256_file(backup_dir / "browser.tar.gz"),
                    size=len(b"tar-bytes"),
                )
            },
        ),
    )
    with pytest.raises(BackupError, match="отсутствует в бэкапе"):
        restore_backup(backup_dir, components=(COMPONENT_POSTGRES,))


# ------------------------------------------------------------------ unit: argv команд pg


def test_pg_dump_cmd_direct() -> None:
    target = PgTarget(host="db.example", port=5433, user="u", password="p", database="jobhunter")
    assert pg_dump_cmd(target) == [
        "pg_dump", "-h", "db.example", "-p", "5433", "-U", "u", "-d", "jobhunter", "-Fc",
    ]


def test_pg_dump_cmd_docker() -> None:
    target = PgTarget(
        host="ignored", port=5433, user="u", password="p", database="jobhunter",
        container="pg-1",
    )
    assert pg_dump_cmd(target) == [
        "docker", "exec", "-i", "-e", "PGPASSWORD=p", "pg-1",
        "pg_dump", "-h", "localhost", "-p", "5432", "-U", "u", "-d", "jobhunter", "-Fc",
    ]


def test_pg_restore_cmd_docker() -> None:
    target = PgTarget(
        host="ignored", port=5433, user="u", password="p", database="jobhunter",
        container="pg-1",
    )
    assert pg_restore_cmd(target) == [
        "docker", "exec", "-i", "-e", "PGPASSWORD=p", "pg-1",
        "pg_restore", "-h", "localhost", "-p", "5432", "-U", "u", "-d", "jobhunter",
        "--clean", "--if-exists",
    ]


def test_psql_cmd_direct() -> None:
    target = PgTarget(host="db.example", port=5433, user="u", password="p", database="jobhunter")
    assert psql_cmd(target, "SELECT 1", database="postgres") == [
        "psql", "-h", "db.example", "-p", "5433", "-U", "u", "-d", "postgres",
        "-v", "ON_ERROR_STOP=1", "-tAc", "SELECT 1",
    ]


# ------------------------------------------------------------------ интеграция: postgres


def _pg_target_or_skip() -> PgTarget:
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    password = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    if shutil.which("pg_dump"):
        target = PgTarget(
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=int(os.environ.get("POSTGRES_PORT", "5432")),
            user=user,
            password=password,
            database="postgres",
        )
        try:
            psql_query(target, "SELECT 1")
            return target
        except BackupError:
            pass
    if shutil.which("docker"):
        container = os.environ.get("BACKUP_TEST_PG_CONTAINER", DEFAULT_PG_CONTAINER)
        target = PgTarget(
            host="localhost",
            port=5432,
            user=user,
            password=password,
            database="postgres",
            container=container,
        )
        try:
            psql_query(target, "SELECT 1")
            return target
        except BackupError:
            pass
    pytest.skip("нет pg_dump в PATH и нет доступного postgres-контейнера")


def test_postgres_backup_restore_roundtrip(tmp_path: Path) -> None:
    base = _pg_target_or_skip()
    suffix = uuid.uuid4().hex[:8]
    src_db = f"bb_src_{suffix}"
    dst_db = f"bb_dst_{suffix}"
    src = dataclasses.replace(base, database=src_db)
    dst = dataclasses.replace(base, database=dst_db)
    try:
        psql_query(base, f'CREATE DATABASE "{src_db}"')
        psql_query(src, "CREATE TABLE backup_probe (id int primary key, name text)")
        psql_query(src, "INSERT INTO backup_probe VALUES (1, 'первый'), (2, 'second')")

        dump = tmp_path / "postgres.dump"
        backup_postgres(src, dump)
        assert dump.stat().st_size > 0

        psql_query(base, f'DROP DATABASE "{src_db}"')
        assert not database_exists(src)

        restore_postgres(dst, dump)
        assert database_exists(dst)
        rows = psql_query(dst, "SELECT name FROM backup_probe ORDER BY id")
        assert rows.splitlines() == ["первый", "second"]
    finally:
        for db in (src_db, dst_db):
            with contextlib.suppress(BackupError):
                psql_query(base, f'DROP DATABASE IF EXISTS "{db}"')
