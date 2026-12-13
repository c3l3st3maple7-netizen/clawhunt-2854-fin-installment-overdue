"""The SQL migrations must produce exactly the schema the ORM maps.

The suite builds its schema from the metadata for speed, so this file is the proof that
`scripts/migrate.sh` — the production path, including the status-log table the order asks for —
creates the same tables, columns, nullability and check constraints. It runs on its own
throw-away database so it never disturbs the rest of the run.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from app.db import Base, engine
from app.migrations import (
    MIGRATIONS_DIR,
    VERSION_TABLE,
    apply_migrations,
    database_dsn,
    migration_files,
)

EXPECTED_TABLES = {
    "fin_site_config",
    "fin_payment_plan",
    "fin_payment_item",
    "fin_payment_receipt",
    "fin_payment_item_status_log",
}
STATUS_LOG_COLUMNS = {
    "id",
    "item_id",
    "org_id",
    "site_id",
    "from_status",
    "to_status",
    "trigger_source",
    "operator_id",
    "task_name",
    "detail",
    "created_at",
}


SKIP_DIRS = {".git", "__pycache__", ".venv", ".venv-clean", ".pgdata", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", "deliver"}
DELIVERED_SUFFIXES = {".py", ".md", ".sh", ".sql", ".yml", ".toml", ".txt"}


def delivered_files(root: Path) -> list[Path]:
    """Walk the delivered tree only: a local venv or cluster data is not part of the order."""
    found: list[Path] = []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [name for name in subdirs if name not in SKIP_DIRS]
        for name in files:
            path = Path(directory) / name
            if path.suffix in DELIVERED_SUFFIXES:
                found.append(path)
    return found


def _dsn(database: str) -> str:
    return database_dsn(engine).rsplit("/", 1)[0] + "/" + database


@pytest.fixture(scope="module")
def migrated() -> Iterator[Engine]:
    name = f"qa_2854_mig_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url: URL = engine.url.set(database=name)
    target = create_engine(url, future=True)
    try:
        applied = apply_migrations(target)
        assert applied == [path.name for path in migration_files()], applied
        yield target
    finally:
        target.dispose()
        with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{name}"')


@dataclass(frozen=True)
class Seeded:
    org: uuid.UUID
    plan: uuid.UUID
    item: uuid.UUID


@pytest.fixture()
def seeded(migrated: Engine) -> Seeded:
    ids = Seeded(org=uuid.uuid4(), plan=uuid.uuid4(), item=uuid.uuid4())
    with migrated.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO fin_payment_plan (id, org_id, site_id, contract_id, total_cents)"
                " VALUES (:plan, :org, :org, :org, 100)"
            ),
            {"plan": ids.plan, "org": ids.org},
        )
        conn.execute(
            text(
                "INSERT INTO fin_payment_item"
                " (id, org_id, site_id, plan_id, seq, due_date, amount_cents)"
                " VALUES (:item, :org, :org, :plan, 1, current_date, 100)"
            ),
            {"item": ids.item, "org": ids.org, "plan": ids.plan},
        )
    return ids


def test_migration_files_exist_and_are_ordered() -> None:
    files = migration_files()
    assert [path.name for path in files] == sorted(path.name for path in files)
    assert len(files) >= 5
    assert any("status_log" in path.name for path in files), (
        "the status-log table needs its own migration file"
    )
    assert MIGRATIONS_DIR.is_dir()


def test_migrations_create_every_table(migrated: Engine) -> None:
    tables = set(inspect(migrated).get_table_names())
    assert tables == EXPECTED_TABLES | {VERSION_TABLE}


def test_the_status_log_table_has_every_column_the_order_asks_for(migrated: Engine) -> None:
    columns = {
        column["name"] for column in inspect(migrated).get_columns("fin_payment_item_status_log")
    }
    assert columns == STATUS_LOG_COLUMNS


def test_every_orm_table_matches_the_migrated_schema(migrated: Engine) -> None:
    inspector = inspect(migrated)
    for table in Base.metadata.sorted_tables:
        orm_columns = {column.name: bool(column.nullable) for column in table.columns}
        migrated_columns = {
            column["name"]: bool(column["nullable"])
            for column in inspector.get_columns(table.name)
        }
        assert migrated_columns == orm_columns, table.name

        orm_checks = {
            constraint.name
            for constraint in table.constraints
            if constraint.__class__.__name__ == "CheckConstraint"
        }
        migrated_checks = {
            constraint["name"] for constraint in inspector.get_check_constraints(table.name)
        }
        assert migrated_checks == orm_checks, table.name


def test_every_orm_table_keeps_the_common_columns() -> None:
    for table in Base.metadata.sorted_tables:
        if table.name == "fin_payment_item_status_log":
            # Append-only audit table: created_at + operator_id/task_name, no update or delete.
            assert {"created_at", "operator_id", "task_name"} <= {c.name for c in table.columns}
            continue
        names = {column.name for column in table.columns}
        assert {"id", "org_id", "site_id", "created_at", "created_by", "updated_at",
                "deleted_at"} <= names, table.name


def test_applying_again_is_a_no_op(migrated: Engine) -> None:
    assert apply_migrations(migrated) == []
    with migrated.connect() as conn:
        versions = conn.execute(text(f"SELECT count(*) FROM {VERSION_TABLE}")).scalar_one()
    assert versions == len(migration_files())


def test_the_migrated_database_refuses_a_negative_receipt(migrated: Engine, seeded: Seeded) -> None:
    with pytest.raises(IntegrityError):
        with migrated.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO fin_payment_receipt"
                    " (id, org_id, site_id, item_id, amount_cents, settle_date, trigger_source)"
                    " VALUES (:id, :org, :org, :item, -1, current_date, 'api')"
                ),
                {"id": uuid.uuid4(), "org": seeded.org, "item": seeded.item},
            )


def test_the_migrated_database_refuses_an_unknown_status(migrated: Engine, seeded: Seeded) -> None:
    with pytest.raises(IntegrityError):
        with migrated.begin() as conn:
            conn.execute(
                text("UPDATE fin_payment_item SET status = 'half_paid' WHERE id = :item"),
                {"item": seeded.item},
            )


def test_the_migrated_status_log_refuses_a_non_change(migrated: Engine, seeded: Seeded) -> None:
    with pytest.raises(IntegrityError):
        with migrated.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO fin_payment_item_status_log"
                    " (id, item_id, org_id, site_id, from_status, to_status, trigger_source)"
                    " VALUES (:id, :item, :org, :org, 'pending', 'pending', 'api')"
                ),
                {"id": uuid.uuid4(), "item": seeded.item, "org": seeded.org},
            )


def test_no_deliverable_leaks_an_absolute_workspace_path() -> None:
    root = Path(__file__).resolve().parent.parent
    needle = "/work" + "space/"
    for path in delivered_files(root):
        assert needle not in path.read_text(encoding="utf-8", errors="ignore"), path


def test_a_dropped_table_is_recreated_by_the_next_migrate(migrated: Engine) -> None:
    # A test run can leave the version table behind while the tables are gone; migrate repairs it.
    with migrated.begin() as conn:
        conn.execute(text("DROP TABLE fin_payment_receipt"))
    assert not inspect(migrated).has_table("fin_payment_receipt")
    applied = apply_migrations(migrated)
    assert applied == ["005_payment_receipt.sql"]
    assert inspect(migrated).has_table("fin_payment_receipt")
