#!/bin/sh
# Fast shutdown so in-flight commits finish.
set -eu
cd "$(dirname "$0")/.."
BASE=${PG_BASE:-$PWD/.pgdata}
if [ -z "${PG_BIN:-}" ]; then
  if command -v pg_config >/dev/null 2>&1; then
    PG_BIN=$(pg_config --bindir)
    PG_LIB=$(pg_config --libdir)
  else
    PG_BIN=$PWD/../.pg16/root/bin
    PG_LIB=$PWD/../.pg16/root/lib
  fi
fi
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
"$PG_BIN/pg_ctl" -D "$BASE/data" -m fast -w -t 30 stop >/dev/null 2>&1 || true
