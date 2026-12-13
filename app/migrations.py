"""Plain SQL migrations, applied in file order and recorded in `fin_schema_migration`.

The schema of this order is small (five tables), so the migration is a directory of reviewable
`.sql` files instead of an Alembic tree: CI applies them to an empty PostgreSQL 16 database and
`tests/test_schema.py` compares the result with the ORM metadata, so the two can never drift
without a failing test. Moving to Alembic later means generating one revision per file, in order.
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import Engine, text

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
VERSION_TABLE = "fin_schema_migration"

VERSION_DDL = f"""
CREATE TABLE IF NOT EXISTS {VERSION_TABLE} (
    version VARCHAR(120) PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def migration_files(directory: Path | None = None) -> list[Path]:
    root = directory or MIGRATIONS_DIR
    return sorted(path for path in root.glob("*.sql") if path.is_file())


def applied_versions(engine: Engine) -> set[str]:
    with engine.begin() as conn:
        exists = conn.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"), {"name": VERSION_TABLE}
        ).scalar()
        if not exists:
            return set()
        rows = conn.execute(text(f"SELECT version FROM {VERSION_TABLE}")).scalars().all()
    return set(rows)


def apply_migrations(engine: Engine, directory: Path | None = None) -> list[str]:
    """Apply every not-yet-applied file inside its own transaction. Returns the versions applied."""
    files = migration_files(directory)
    if not files:
        raise RuntimeError(f"no migration files under {directory or MIGRATIONS_DIR}")
    with engine.begin() as conn:
        conn.execute(text(VERSION_DDL))
    done = applied_versions(engine)
    applied: list[str] = []
    for path in files:
        version = path.name
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        with engine.begin() as conn:
            for statement in split_statements(sql):
                conn.execute(text(statement))
            conn.execute(
                text(f"INSERT INTO {VERSION_TABLE} (version) VALUES (:version)"),
                {"version": version},
            )
        applied.append(version)
    return applied


def split_statements(sql: str) -> list[str]:
    """Split on semicolons outside dollar-quoted bodies and line comments."""
    statements: list[str] = []
    buffer: list[str] = []
    in_dollar = False
    for raw_line in sql.splitlines():
        line = raw_line.split("--", 1)[0] if not in_dollar else raw_line
        if line.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        buffer.append(line)
        if not in_dollar and line.rstrip().endswith(";"):
            statement = "\n".join(buffer).strip().rstrip(";").strip()
            if statement:
                statements.append(statement)
            buffer = []
    tail = "\n".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def database_dsn(engine: Engine) -> str:
    """Unmasked libpq DSN, for the scripts that need a second connection (test databases).

    Two traps, both handled here: `str(url)` returns the masked form (`:***@`), so the URL object
    itself is rendered with hide_password=False; and libpq does not understand the SQLAlchemy
    driver suffix, so `postgresql+psycopg://` becomes `postgresql://`.
    """
    rendered = engine.url.render_as_string(hide_password=False)
    return re.sub(r"^postgresql\+[A-Za-z0-9_]+://", "postgresql://", rendered)
