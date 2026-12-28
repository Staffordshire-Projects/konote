#!/bin/bash
# ==============================================================================
# KoNote Ops — Database Backup
# ==============================================================================
# Runs inside the ops container. Connects directly to db:5432 and audit_db:5432
# over the Docker backend network (no docker compose exec needed).
#
# - Dumps both databases (main + audit) in custom format (-Fc, compressed)
# - Notes how many records each table held, for the weekly test restore
# - Sends an encrypted copy to storage away from this server, if set up
# - Alerts if anything fails; pings HEALTHCHECK_PING_URL only if all of it worked
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
AUDIT_RETENTION_DAYS="${AUDIT_RETENTION_DAYS:-90}"
RETRY_DELAY="${OPS_RETRY_DELAY:-60}"
TIMESTAMP=$(date +%Y-%m-%d_%H%M)

cleanup() { rm -f "$BACKUP_DIR"/*.partial "$BACKUP_DIR"/*.partial.ok; }
alert_on_failure "the backup of $TIMESTAMP FAILED. Check the ops container logs today."

mkdir -p "$BACKUP_DIR"
echo "[$TIMESTAMP] Starting KoNote backup..."

# Dump one database and count its records at the same moment. The file gets its
# real name only when complete, so a broken file is never the newest backup.
dump_db() {
    local out="$BACKUP_DIR/$1_$TIMESTAMP.dump"
    rm -f "$out.partial.ok"
    PGHOST="$2" PGUSER="$3" PGPASSWORD="$4" PGDATABASE="$5" OUT="$out.partial" \
        psql -X -q -At -v ON_ERROR_STOP=1 > "$out.counts.partial" <<SQL || return 1
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS snap \\gset
\\setenv SNAP :snap
\\! pg_dump -Fc --snapshot="\$SNAP" -f "\$OUT" && touch "\$OUT.ok"
$COUNT_SQL
COMMIT;
SQL
    [ -e "$out.partial.ok" ] && [ -s "$out.partial" ] && [ -s "$out.counts.partial" ] || return 1
    rm -f "$out.partial.ok"
    mv "$out.counts.partial" "$out.counts" && mv "$out.partial" "$out"
}

dump_with_retry() {
    echo "  Backing up $1 database..."
    if ! dump_db "$@"; then
        echo "  WARNING: $1 dump failed, retrying in ${RETRY_DELAY}s..."
        sleep "$RETRY_DELAY"
        dump_db "$@"
    fi
    echo "  $1 backup: $(du -h "$BACKUP_DIR/$1_$TIMESTAMP.dump" | cut -f1)"
}

dump_with_retry main db "$POSTGRES_USER" "$POSTGRES_PASSWORD" "${POSTGRES_DB:-konote}"
dump_with_retry audit audit_db "$AUDIT_POSTGRES_USER" "$AUDIT_POSTGRES_PASSWORD" "${AUDIT_POSTGRES_DB:-konote_audit}"

# Size check — alert if this backup is less than half the previous one
PREVIOUS=$(ls -1t "$BACKUP_DIR"/main_*.dump | sed -n 2p)
if [ -n "$PREVIOUS" ]; then
    NOW_BYTES=$(stat -c%s "$BACKUP_DIR/main_$TIMESTAMP.dump")
    BEFORE_BYTES=$(stat -c%s "$PREVIOUS")
    if [ "$NOW_BYTES" -lt $((BEFORE_BYTES / 2)) ]; then
        alert "the backup is much smaller than the last one ($NOW_BYTES bytes, was $BEFORE_BYTES). Check that no records are missing."
    fi
fi

# Copy away from this server
if offsite_configured; then
    FAILURE_MESSAGE="the backup of $TIMESTAMP was made but could NOT be copied off the server. Check the ops container logs today."
    echo "  Sending encrypted copies to ${BACKUP_S3_ENDPOINT:-}..."
    for name in main audit; do
        send_offsite "$BACKUP_DIR/${name}_$TIMESTAMP.dump" "$name/${name}_$TIMESTAMP.dump.age"
    done
    date -u +"%Y-%m-%d %H:%M UTC" > "$BACKUP_DIR/.last-offsite"
    echo "  Off-server copies: sent"
else
    echo "  WARNING: No off-server copy is set up. If this server is lost, every backup is lost with it."
    echo "           Run scripts/setup-offsite-backup.sh to set it up."
fi

# Clean up old backups
echo "  Cleaning up backups older than $RETENTION_DAYS days (main) and $AUDIT_RETENTION_DAYS days (audit)..."
find "$BACKUP_DIR" -name "main_*.dump*" -mtime +"$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "audit_*.dump*" -mtime +"$AUDIT_RETENTION_DAYS" -delete

# "Still alive" ping — a monitor outside this server alerts when it stops
if [ -n "${HEALTHCHECK_PING_URL:-}" ]; then
    curl -sS -m 10 --retry 3 "$HEALTHCHECK_PING_URL" >/dev/null || echo "  WARNING: Healthcheck ping failed (non-fatal)"
fi

echo "[$TIMESTAMP] Backup complete."
