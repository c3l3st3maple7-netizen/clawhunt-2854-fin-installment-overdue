"""Alembic environment: runs the revisions in `alembic/versions/` against $DATABASE_URL.

The connection string comes from the environment (`DATABASE_URL`, falling back to the local QA
database declared in `app/db.py`); it is never written into `alembic.ini`. A caller may also set
`sqlalchemy.url` on the Config object, which is how `tests/test_schema.py` binds the upgrade and
downgrade round trip to its throw-away database.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import create_engine, pool

from alembic import context

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import DATABASE_URL, Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    """Explicit Config option first (test databases), then the environment, then the default."""
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return os.environ.get("DATABASE_URL") or DATABASE_URL


def run_migrations_offline() -> None:
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(get_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_schemas=False,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
