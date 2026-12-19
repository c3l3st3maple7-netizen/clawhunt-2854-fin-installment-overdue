#!/bin/sh
# The production path for the schema: Alembic upgrade to head against $DATABASE_URL.
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
export DATABASE_URL=${DATABASE_URL:-postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55718/qa_2854}
exec "$PY" -m app.migrate "$@"
