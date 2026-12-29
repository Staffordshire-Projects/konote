#!/bin/bash
# ==============================================================================
# KoNote Ops — Weekly Test Restore
# ==============================================================================
# Restores the latest main and audit backups into temporary databases, compares
# the number of records in every table with the numbers noted when the backup
# was made, then drops the temporary databases.
#
# Disable by setting OPS_VERIFY_BACKUPS=false in .env.
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

if [ "${OPS_VERIFY_BACKUPS:-true}" != "true" ]; then
    echo "[$(date)] Backup verification disabled (OPS_VERIFY_BACKUPS=${OPS_VERIFY_BACKUPS})"
    exit 0
fi

TEMP_DB="_backup_verify_$(date +%Y%m%d)"
RESTORED="$(mktemp)"

main_db()  { PGHOST=db       PGUSER="$POSTGRES_USER"       PGPASSWORD="$POSTGRES_PASSWORD"       "$@"; }
audit_db() { PGHOST=audit_db PGUSER="$AUDIT_POSTGRES_USER" PGPASSWORD="$AUDIT_POSTGRES_PASSWORD" "$@"; }

cleanup() {
    rm -f "$RESTORED"
    main_db  dropdb --if-exists "$TEMP_DB" 2>/dev/null || true
    audit_db dropdb --if-exists "$TEMP_DB" 2>/dev/null || true
}
alert_on_failure "the weekly test restore FAILED, so the latest backup may not be usable. Check the ops container logs today."

check() {
    local name="$1" latest
    latest=$(ls -1t "$BACKUP_DIR/${name}"_*.dump 2>/dev/null | head -1 || true)
    if [ -z "$latest" ]; then
        echo "  FAILED: no $name backup found in $BACKUP_DIR"
        return 1
    fi
    echo "  Test restore of $latest"
    "${name}_db" dropdb --if-exists "$TEMP_DB" 2>/dev/null
    "${name}_db" createdb "$TEMP_DB"
    "${name}_db" pg_restore -d "$TEMP_DB" --no-owner --no-privileges --exit-on-error "$latest"
    echo "$COUNT_SQL" | "${name}_db" psql -X -q -At -v ON_ERROR_STOP=1 -d "$TEMP_DB" > "$RESTORED"

    if [ -s "$latest.counts" ]; then
        if ! diff "$latest.counts" "$RESTORED"; then
            echo "  FAILED: the restored records do not match the $name backup (left: expected, right: restored)"
            return 1
        fi
    elif ! awk -F'|' '{ n += $2 } END { exit n > 0 ? 0 : 1 }' "$RESTORED"; then
        echo "  FAILED: the $name backup holds no records"
        return 1
    fi
    echo "  OK: $name — $(wc -l < "$RESTORED") tables, $(awk -F'|' '{ n += $2 } END { print n + 0 }' "$RESTORED") records"
    "${name}_db" dropdb "$TEMP_DB"
}

echo "[$(date)] Starting test restore..."
check main
check audit
echo "[$(date)] Test restore PASSED"
