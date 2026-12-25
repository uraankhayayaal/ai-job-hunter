"""Create the E2E Postgres database if it does not exist.

Run by start_backend.sh before alembic migrations. Connects to the
`postgres` maintenance database as the (super)user and creates
E2E_POSTGRES_DB (default: jobhunter_e2e) so the E2E suite has an
isolated schema that never touches the dev `jobhunter` database.
"""

import os

import psycopg


def main() -> None:
    host = os.environ.get("E2E_POSTGRES_HOST") or os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = int(os.environ.get("E2E_POSTGRES_PORT") or os.environ.get("POSTGRES_PORT", "5433"))
    user = os.environ.get("E2E_POSTGRES_USER") or os.environ.get("POSTGRES_USER", "jobhunter")
    password = os.environ.get("E2E_POSTGRES_PASSWORD") or os.environ.get("POSTGRES_PASSWORD", "")
    db = os.environ.get("E2E_POSTGRES_DB", "jobhunter_e2e")

    with psycopg.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname="postgres",
        autocommit=True,
        connect_timeout=10,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            if cur.fetchone():
                print(f"database {db!r} already exists")
                return
            print(f"creating database {db!r}")
            cur.execute(f'CREATE DATABASE "{db}" OWNER "{user}"')


if __name__ == "__main__":
    main()
