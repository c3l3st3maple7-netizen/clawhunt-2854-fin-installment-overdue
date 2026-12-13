"""CLI: apply the SQL migrations to $DATABASE_URL (the only way the schema is created).

    python -m app.migrate            # applies whatever is pending, prints the versions
"""

from __future__ import annotations

import sys

from app.db import engine
from app.migrations import apply_migrations


def main() -> int:
    applied = apply_migrations(engine)
    if applied:
        for version in applied:
            print(f"applied {version}")
    else:
        print("schema is already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
