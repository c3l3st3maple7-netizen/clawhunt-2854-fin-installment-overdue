#!/bin/sh
# QA gate: real PostgreSQL 16.4 (TCP + SCRAM) + ruff + mypy + pytest.
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
export PG_DB=${PG_DB:-qa_2854}
export DATABASE_URL=${DATABASE_URL:-postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55718/qa_2854}
if [ -x scripts/pg_start.sh ]; then
  sh scripts/pg_start.sh
  trap 'sh scripts/pg_stop.sh >/dev/null 2>&1 || true' EXIT INT TERM
fi
"$PY" -m ruff check --force-exclude .
"$PY" -m mypy app tests
"$PY" -m pytest "$@"
