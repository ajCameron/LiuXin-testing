"""Recoverable PostgreSQL test schemas. Credentials stay in the environment."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

from .ownership import CleanupError, atomic_json, read_json, root_path


def _connect(key):
    if key != "LIUXIN_TEST_POSTGRES_URL" or not os.environ.get(key):
        raise CleanupError("PostgreSQL recovery requires LIUXIN_TEST_POSTGRES_URL")
    try:
        import psycopg

        return psycopg.connect(
            os.environ[key],
            connect_timeout=2,
            options="-c lock_timeout=1000 -c statement_timeout=2000",
        )
    except ImportError:
        import psycopg2

        return psycopg2.connect(
            os.environ[key],
            connect_timeout=2,
            options="-c lock_timeout=1000 -c statement_timeout=2000",
        )


def _database(cursor):
    cursor.execute(
        "SELECT current_database(), inet_server_addr()::text, inet_server_port()"
    )
    # Unix sockets report NULL inet_server_addr/port. Include the public
    # connection endpoint so a different local cluster cannot clear this lease.
    info = cursor.connection.info
    return list(cursor.fetchone()) + [info.host, info.port]


def _cleanup(path):
    if path.is_symlink():
        raise CleanupError("Linked external resource record")
    record = read_json(path)
    schema = record["schema"]
    if (
        not schema.startswith("liuxin_test_")
        or len(schema) != 44
        or any(c not in "0123456789abcdef" for c in schema[12:])
    ):
        raise CleanupError("Invalid owned schema name")
    marker = "liuxin_owner_" + schema[12:]
    with contextlib.closing(_connect(record["environment"])) as connection:
        with connection, connection.cursor() as cursor:
            if _database(cursor) != record["database"]:
                raise CleanupError(
                    "Configured test database differs from the recorded owner"
                )
            cursor.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (marker,))
            if cursor.fetchone() is None:
                cursor.execute(
                    "SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)
                )
                if cursor.fetchone() is not None:
                    raise CleanupError("Schema exists without its reservation marker")
            else:
                cursor.execute(
                    f'SELECT run_id, token, target FROM "{marker}".ownership'
                )
                if cursor.fetchall() != [(record["run_id"], record["token"], schema)]:
                    raise CleanupError("PostgreSQL schema ownership marker differs")
                cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
                cursor.execute(f'DROP SCHEMA "{marker}" CASCADE')
        path.unlink()


def recover_resources(root, run_id):
    for path in (Path(root) / "evidence" / run_id).glob("postgres-*.json"):
        cleanup_resource(path)


def cleanup_resource(path):
    """Bound the whole connection/query operation, including DNS and socket stalls."""
    from .process import start_process, stop_process

    process = start_process(
        [
            sys.executable,
            "-B",
            str(Path(__file__).with_name("_resource_worker.py")),
            str(path),
        ],
        register=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        output, _ = process.communicate(timeout=5)
        if process.returncode:
            raise CleanupError(
                f"External resource pending: {path}: {output.strip()[:80]}"
            )
    except subprocess.TimeoutExpired as error:
        raise CleanupError(f"External resource deadline exceeded: {path}") from error
    finally:
        stop_process(process)


def release_postgres_schema(schema):
    """Release one schema allocated by this run, with bounded external waits."""
    run_id = os.environ.get("LIUXIN_TEST_RUN_ID")
    if (
        not run_id
        or not schema.startswith("liuxin_test_")
        or len(schema) != 44
        or any(c not in "0123456789abcdef" for c in schema[12:])
    ):
        raise CleanupError("Invalid owned PostgreSQL schema")
    path = root_path() / "evidence" / run_id / ("postgres-" + schema + ".json")
    cleanup_resource(path)


def new_postgres_schema(*, create=False):
    """Reserve a fresh schema name in the configured disposable test database.

    A separate transactionally marked namespace owns the name even before tests
    create it, or if they deliberately drop it. This avoids adding tables to a
    catalogue whose creation/emptiness is under test. Only this allocator's UUID
    names are eligible; callers cannot register an existing arbitrary schema.
    """
    run_id = os.environ.get("LIUXIN_TEST_RUN_ID")
    if not run_id:
        raise CleanupError("new_postgres_schema requires an owned test run")
    schema = "liuxin_test_" + uuid.uuid4().hex
    marker = "liuxin_owner_" + schema[12:]
    path = root_path() / "evidence" / run_id / ("postgres-" + schema + ".json")
    record = dict(
        schema=schema,
        run_id=run_id,
        token=uuid.uuid4().hex,
        environment="LIUXIN_TEST_POSTGRES_URL",
    )
    with contextlib.closing(_connect(record["environment"])) as connection:
        with connection, connection.cursor() as cursor:
            record["database"] = _database(cursor)
            cursor.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,))
            if cursor.fetchone() is not None:
                raise CleanupError("Generated schema already exists; refusing adoption")
            atomic_json(path, record)
            cursor.execute(f'CREATE SCHEMA "{marker}"')
            cursor.execute(
                f'CREATE TABLE "{marker}".ownership (run_id text, token text, target text)'
            )
            cursor.execute(
                f'INSERT INTO "{marker}".ownership VALUES (%s, %s, %s)',
                (run_id, record["token"], schema),
            )
            if create:
                cursor.execute(f'CREATE SCHEMA "{schema}"')
    return schema


@contextlib.contextmanager
def postgres_schema():
    schema = new_postgres_schema(create=True)
    path = (
        root_path()
        / "evidence"
        / os.environ["LIUXIN_TEST_RUN_ID"]
        / ("postgres-" + schema + ".json")
    )
    try:
        yield schema
    finally:
        cleanup_resource(path)
