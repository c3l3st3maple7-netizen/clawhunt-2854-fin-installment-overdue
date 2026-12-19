"""The Alembic migrations must produce exactly the schema the ORM maps.

The suite builds its schema from the metadata for speed, so this file is the proof that
`scripts/migrate.sh` — the production path, now `alembic upgrade head`, including the
`payment_item_status_logs` table the order names — creates the same tables, columns, nullability
and check constraints. It also runs the full `upgrade head -> downgrade base -> upgrade head`
round trip on its own throw-away database, so every revision's `downgrade()` is exercised and
the schema can always be rebuilt from empty.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.db import Base, PaymentItem, PaymentItemStatusLog, engine
from app.migrations import (
    ALEMBIC_DIR,
    ALEMBIC_INI,
    VERSIONS_DIR,
    alembic_config,
    database_dsn,
    revision_files,
)

EXPECTED_TABLES = {
    "fin_site_config",
    "fin_payment_plan",
    "fin_payment_item",
    "fin_payment_receipt",
    "payment_item_status_logs",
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
VERSION_TABLE = "alembic_version"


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


def _temp_url() -> tuple[str, URL, str]:
    name = f"qa_2854_mig_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url: URL = engine.url.set(database=name)
    return name, url, url.render_as_string(hide_password=False)


def _drop_temp(name: str) -> None:
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')


@contextmanager
def _temp_database() -> Iterator[tuple[Engine, str]]:
    name, url, rendered = _temp_url()
    target = create_engine(url, future=True)
    try:
        yield target, rendered
    finally:
        target.dispose()
        _drop_temp(name)


@pytest.fixture(scope="module")
def migrated() -> Iterator[Engine]:
    name, url, rendered = _temp_url()
    target = create_engine(url, future=True)
    try:
        command.upgrade(alembic_config(rendered), "head")
        yield target
    finally:
        target.dispose()
        _drop_temp(name)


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


def test_alembic_tree_exists_with_a_linear_revision_chain() -> None:
    assert ALEMBIC_INI.is_file()
    assert ALEMBIC_DIR.is_dir()
    assert VERSIONS_DIR.is_dir()
    assert (ALEMBIC_DIR / "env.py").is_file()
    files = revision_files()
    assert files == sorted(files)
    assert len(files) >= 5
    assert any("status_log" in path.name for path in files), (
        "the status-log table needs its own revision"
    )
    script = ScriptDirectory.from_config(alembic_config())
    heads = script.get_heads()
    assert len(heads) == 1, heads
    revisions = list(script.walk_revisions())  # head first, then down to base
    assert len(revisions) == len(files)
    assert revisions[0].revision == heads[0]
    for index in range(len(revisions) - 1):
        assert revisions[index].down_revision == revisions[index + 1].revision
    assert revisions[-1].down_revision is None
    assert script.get_current_head() == revisions[0].revision


def test_requirements_pin_alembic() -> None:
    requirements = (Path(__file__).resolve().parent.parent / "requirements.txt").read_text(
        encoding="utf-8"
    )
    assert any(line.strip().startswith("alembic==") for line in requirements.splitlines())


def test_migrations_create_every_table(migrated: Engine) -> None:
    tables = set(inspect(migrated).get_table_names())
    assert tables == EXPECTED_TABLES | {VERSION_TABLE}
    assert "fin_payment_item_status_log" not in tables


def test_the_orm_status_log_model_uses_the_table_name_from_the_order() -> None:
    assert PaymentItemStatusLog.__tablename__ == "payment_item_status_logs"


def test_the_status_log_table_has_every_column_the_order_asks_for(migrated: Engine) -> None:
    columns = {
        column["name"]
        for column in inspect(migrated).get_columns("payment_item_status_logs")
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
        if table.name == "payment_item_status_logs":
            # Append-only audit table: created_at + operator_id/task_name, no update or delete.
            assert {"created_at", "operator_id", "task_name"} <= {c.name for c in table.columns}
            continue
        names = {column.name for column in table.columns}
        assert {"id", "org_id", "site_id", "created_at", "created_by", "updated_at",
                "deleted_at"} <= names, table.name


def test_upgrading_again_is_a_no_op(migrated: Engine) -> None:
    cfg = alembic_config(migrated.url.render_as_string(hide_password=False))
    command.upgrade(cfg, "head")
    with migrated.connect() as conn:
        versions = conn.execute(text(f"SELECT version_num FROM {VERSION_TABLE}")).scalars().all()
    assert len(versions) == 1
    assert versions[0] == ScriptDirectory.from_config(cfg).get_current_head()


def test_upgrade_downgrade_base_and_upgrade_head_round_trip() -> None:
    with _temp_database() as (target, url):
        cfg = alembic_config(url)
        command.upgrade(cfg, "head")
        assert set(inspect(target).get_table_names()) == EXPECTED_TABLES | {VERSION_TABLE}

        # Every revision has a downgrade(): step back to 0003 first and watch the last two
        # revisions' tables disappear while the first three stay.
        command.downgrade(cfg, "0003_payment_item")
        tables_after_partial = set(inspect(target).get_table_names())
        assert tables_after_partial == {
            "fin_site_config",
            "fin_payment_plan",
            "fin_payment_item",
            VERSION_TABLE,
        }
        assert not inspect(target).has_table("payment_item_status_logs")
        assert not inspect(target).has_table("fin_payment_receipt")

        # Full downgrade to base leaves no business table and an empty alembic_version.
        command.downgrade(cfg, "base")
        assert not (EXPECTED_TABLES & set(inspect(target).get_table_names()))
        with target.connect() as conn:
            assert conn.execute(text(f"SELECT count(*) FROM {VERSION_TABLE}")).scalar_one() == 0

        # Rebuild from empty: same tables, columns and check constraints come back.
        command.upgrade(cfg, "head")
        inspector = inspect(target)
        assert set(inspector.get_table_names()) == EXPECTED_TABLES | {VERSION_TABLE}
        assert {c["name"] for c in inspector.get_columns("payment_item_status_logs")} == (
            STATUS_LOG_COLUMNS
        )
        assert {c["name"] for c in inspector.get_columns("fin_payment_item")} == {
            column.name for column in PaymentItem.__table__.columns
        }
        checks = {
            c["name"] for c in inspector.get_check_constraints("payment_item_status_logs")
        }
        assert checks == {"ck_status_log_from", "ck_status_log_to", "ck_status_log_actual_change"}
        with target.connect() as conn:
            version = conn.execute(text(f"SELECT version_num FROM {VERSION_TABLE}")).scalar_one()
        assert version == ScriptDirectory.from_config(cfg).get_current_head()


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
                    "INSERT INTO payment_item_status_logs"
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
