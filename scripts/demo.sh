#!/bin/sh
# Start a throw-away PostgreSQL 16, apply the migrations, then run the end-to-end demo.
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
export PG_DB=${PG_DB:-qa_2854_demo}
export DATABASE_URL=${DATABASE_URL:-postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55718/qa_2854_demo}
if [ -z "${SKIP_PG_START:-}" ] && [ -x scripts/pg_start.sh ]; then
  sh scripts/pg_start.sh
  trap 'sh scripts/pg_stop.sh >/dev/null 2>&1 || true' EXIT INT TERM
fi
"$PY" -m app.migrate
"$PY" scripts/demo.py
