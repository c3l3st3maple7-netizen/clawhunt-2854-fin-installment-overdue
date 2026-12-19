"""CLI over Alembic: apply (or roll back) the schema migrations against $DATABASE_URL.

    python -m app.migrate                    # alembic upgrade head
    python -m app.migrate downgrade base     # alembic downgrade base
    python -m app.migrate current            # revision the database is on
    python -m app.migrate history            # the revision chain
"""

from __future__ import annotations

import sys

from alembic import command
from app.migrations import alembic_config

USAGE = "usage: python -m app.migrate [upgrade [rev] | downgrade <rev> | current | history]"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cfg = alembic_config()
    if not args or args[0] == "upgrade":
        command.upgrade(cfg, args[1] if len(args) > 1 else "head")
    elif args[0] == "downgrade":
        command.downgrade(cfg, args[1] if len(args) > 1 else "-1")
    elif args[0] == "current":
        command.current(cfg)
    elif args[0] == "history":
        command.history(cfg)
    else:
        print(USAGE, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
