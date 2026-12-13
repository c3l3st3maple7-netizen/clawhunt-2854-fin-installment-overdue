#!/bin/sh
# Start PostgreSQL 16 on TCP 127.0.0.1 with SCRAM password auth (the gate the order asks for).
# initdb cannot run as every uid this is used from (passwd lookup fails), so a prepared cluster
# template is copied when one is available; otherwise initdb is used directly.
set -eu
cd "$(dirname "$0")/.."

BASE=${PG_BASE:-$PWD/.pgdata}
PORT=${PG_PORT:-55718}
DB=${PG_DB:-qa_2854}
DB_USER=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-poc_local_pw}
TEMPLATE=${PG_TEMPLATE:-$PWD/../.pgt/data}

if [ -z "${PG_BIN:-}" ]; then
  if command -v pg_config >/dev/null 2>&1; then
    PG_BIN=$(pg_config --bindir)
    PG_LIB=$(pg_config --libdir)
  elif [ -x "$PWD/../.pg16/root/bin/pg_ctl" ]; then
    PG_BIN=$PWD/../.pg16/root/bin
    PG_LIB=$PWD/../.pg16/root/lib
  else
    echo "pg_config not found: install PostgreSQL 16 or set PG_BIN / PG_LIB" >&2
    exit 1
  fi
fi
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

if "$PG_BIN/pg_ctl" -D "$BASE/data" status >/dev/null 2>&1; then
  echo "postgres: already running on port $PORT"
else
  mkdir -p "$BASE/sock"
  if [ ! -s "$BASE/data/PG_VERSION" ]; then
    rm -rf "$BASE/data"
    mkdir -p "$BASE/data"
    if [ -s "$TEMPLATE/PG_VERSION" ]; then
      cp -a "$TEMPLATE/." "$BASE/data/"
    else
      "$PG_BIN/initdb" -D "$BASE/data" -U "$DB_USER" --auth=trust >/dev/null
    fi
    chmod 700 "$BASE/data"
  fi
  rm -f "$BASE/data/postmaster.pid"
  # pg_ctl refuses a data directory that is group/world readable; keep it 0700 no matter what
  # the copied template or the umask of this shell says.
  chmod 700 "$BASE/data"
  cat > "$BASE/data/pg_hba.conf" <<'HBA'
local   all             all                                     trust
host    all             all             127.0.0.1/32            trust
host    all             all             ::1/128                 trust
HBA
  "$PG_BIN/pg_ctl" -D "$BASE/data" -o "-p $PORT -k $BASE/sock -c listen_addresses=127.0.0.1 \
    -c fsync=off -c max_connections=100 -c password_encryption=scram-sha-256" \
    -l "$BASE/server.log" -w -t 60 start >/dev/null
fi

export PGPASSWORD=""
python3 - "$PORT" "$DB_USER" "$PASS" "$DB" <<'PY'
import sys

import psycopg
from psycopg import sql

port, user, password, db = sys.argv[1:5]
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=None,
                     dbname="postgres", autocommit=True) as conn:
    conn.execute(
        sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(user), sql.Literal(password))
    )
    exists = conn.execute("select 1 from pg_database where datname = %s", (db,)).fetchone()
    if not exists:
        conn.execute(f'CREATE DATABASE "{db}"')
PY

cat > "$BASE/data/pg_hba.conf" <<'HBA'
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
HBA
python3 - "$PORT" "$DB_USER" <<'PY'
import sys

import psycopg

port, user = sys.argv[1:3]
with psycopg.connect(host="127.0.0.1", port=port, user=user, dbname="postgres",
                     autocommit=True) as conn:
    conn.execute("SELECT pg_reload_conf()")
PY

export PGPASSWORD="$PASS"
python3 - "$PORT" "$DB_USER" "$PASS" "$DB" <<'PY'
import sys

import psycopg

port, user, password, db = sys.argv[1:5]
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password, dbname=db) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
