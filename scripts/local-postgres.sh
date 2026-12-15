#!/usr/bin/env bash
# Start a throwaway local Postgres for the tests and print its TEST_DATABASE_URL.
#
# Used by the agents' final full check before a PR is marked ready (DEVELOPMENT.md §4,
# "When the tests run"): the same engine as production (Supabase runs Postgres), free, and
# nothing leaves the session. Never point the tests at Supabase: they create and wipe
# their own databases.
#
# The cloud sessions have Postgres 16 installed but stopped. Safe to run again: it only
# starts what isn't running and creates what's missing.
#
#   export TEST_DATABASE_URL=$(bash scripts/local-postgres.sh)
#   uv run pytest -n auto
set -euo pipefail

VERSION=$(ls /usr/lib/postgresql 2>/dev/null | sort -n | tail -1)
if [ -z "$VERSION" ]; then
  echo "Postgres isn't installed here (expected under /usr/lib/postgresql)." >&2
  exit 1
fi

# Start the default cluster if it's down (pg_lsclusters: "16 main 5432 down ...").
if ! pg_lsclusters --no-header | awk -v v="$VERSION" '$1 == v && $2 == "main" && $4 == "online"' | grep -q .; then
  pg_ctlcluster "$VERSION" main start >&2
fi

as_postgres() { su postgres -c "$1"; }
# A known local-only password, the same as CI's throwaway Postgres.
as_postgres "psql -qc \"ALTER USER postgres PASSWORD 'postgres'\"" >&2
if ! as_postgres "psql -tAc \"SELECT 1 FROM pg_database WHERE datname = 'test_db'\"" | grep -q 1; then
  as_postgres "createdb test_db" >&2
fi

echo "postgresql://postgres:postgres@localhost:5432/test_db"
