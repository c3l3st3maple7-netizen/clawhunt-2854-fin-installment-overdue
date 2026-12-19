"""Alembic helpers: locate the migration tree and build a Config for a database URL.

The schema is owned by the Alembic revisions under `alembic/versions/`. `alembic/env.py` reads
`DATABASE_URL` from the environment, the same variable the application uses; a caller (the test
suite) can instead bind a Config to an explicit URL with `alembic_config(database_url)`.
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic.config import Config
from sqlalchemy import Engine

ROOT = Path(__file__).resolve().parent.parent
ALEMBIC_DIR = ROOT / "alembic"
VERSIONS_DIR = ALEMBIC_DIR / "versions"
ALEMBIC_INI = ROOT / "alembic.ini"


def alembic_config(database_url: str | None = None) -> Config:
    """A Config rooted at this repository, optionally bound to an explicit database URL."""
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    if database_url is not None:
        # configparser interpolates `%`, so escape it in URLs that carry one.
        cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def revision_files() -> list[Path]:
    """The Python revision modules under alembic/versions, ordered by filename."""
    return sorted(path for path in VERSIONS_DIR.glob("*.py") if path.is_file())


def database_dsn(engine: Engine) -> str:
    """Unmasked libpq DSN, for the scripts that need a second connection (test databases).

    Two traps, both handled here: `str(url)` returns the masked form (`:***@`), so the URL object
    itself is rendered with hide_password=False; and libpq does not understand the SQLAlchemy
    driver suffix, so `postgresql+psycopg://` becomes `postgresql://`.
    """
    rendered = engine.url.render_as_string(hide_password=False)
    return re.sub(r"^postgresql\+[A-Za-z0-9_]+://", "postgresql://", rendered)
