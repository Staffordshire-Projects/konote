#!/bin/bash
# ==============================================================================
# KoNote Ops — Delete the databases that a restore replaced
# ==============================================================================
# A restore keeps the old databases, in case the wrong backup was chosen. They
# hold participant information, so delete them once the restored site is right.
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

on_main()  { PGHOST=db       PGUSER="$POSTGRES_USER"       PGPASSWORD="$POSTGRES_PASSWORD"       "$@"; }
on_audit() { PGHOST=audit_db PGUSER="$AUDIT_POSTGRES_USER" PGPASSWORD="$AUDIT_POSTGRES_PASSWORD" "$@"; }

for name in main audit; do
    "on_$name" psql -X -q -At -d postgres \
        -c "SELECT datname FROM pg_database WHERE datname ~ '^replaced_[0-9]{14}\$'" | while read -r old; do
        "on_$name" dropdb "$old" < /dev/null
        echo "Deleted $old ($name)"
    done
done
