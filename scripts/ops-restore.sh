#!/bin/bash
# ==============================================================================
# KoNote Ops — Restore both databases from a backup
# ==============================================================================
# Called by scripts/restore-backup.sh, which stops KoNote first. Do not run it
# while staff are working.
#
#   ops-restore.sh 2026-12-28_0200     (BACKUP_SECRET_KEY set for .age files)
#
# Each backup is restored into a new database first. The databases in use are
# replaced only when both have been restored without an error.
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

STAMP="${1:?Give the date and time of the backup, such as 2026-12-28_0200}"
[[ "$STAMP" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}$ ]] || { echo "Not a backup date: $STAMP"; exit 1; }
NOW=$(date +%Y%m%d%H%M%S)
WORK="$(mktemp -d)"
on_main()  { PGHOST=db       PGUSER="$POSTGRES_USER"       PGPASSWORD="$POSTGRES_PASSWORD"       "$@"; }
on_audit() { PGHOST=audit_db PGUSER="$AUDIT_POSTGRES_USER" PGPASSWORD="$AUDIT_POSTGRES_PASSWORD" "$@"; }

cleanup() {
    rm -rf "$WORK"
    on_main dropdb --if-exists "restore_$NOW" 2>/dev/null || true
    on_audit dropdb --if-exists "restore_$NOW" 2>/dev/null || true
}
trap cleanup EXIT

prepare() {
    local name="$1" file="$BACKUP_DIR/$1_$STAMP.dump" records
    if [ ! -f "$file" ] && [ -f "$file.age" ]; then
        echo "  Opening the encrypted $name copy..."
        printf '%s\n' "${BACKUP_SECRET_KEY:?This copy is encrypted: the backup key is needed}" \
            | age -d -i - -o "$WORK/$name.dump" "$file.age"
        file="$WORK/$name.dump"
    fi
    [ -f "$file" ] || { echo "  There is no $name backup for $STAMP in the backups folder."; exit 1; }
    echo "  Restoring the $name backup..."
    "on_$name" createdb "restore_$NOW"
    "on_$name" pg_restore -d "restore_$NOW" --no-owner --no-privileges --exit-on-error "$file"
    echo "$COUNT_SQL" | "on_$name" psql -X -q -At -v ON_ERROR_STOP=1 -d "restore_$NOW" > "$WORK/counts"
    records=$(awk -F'|' '{ n += $2 } END { print n + 0 }' "$WORK/counts")
    [ "$records" -gt 0 ] || { echo "  The $name backup holds no records."; exit 1; }
    echo "  $name: $records records"
}

# Swap the restored database in. The replaced one is kept under another name.
swap() {
    local name="$1" db="$2"
    "on_$name" psql -X -q -v ON_ERROR_STOP=1 -d postgres >/dev/null <<SQL
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$db', 'restore_$NOW');
ALTER DATABASE "$db" RENAME TO "replaced_$NOW";
ALTER DATABASE "restore_$NOW" RENAME TO "$db";
SQL
}

prepare main
prepare audit
swap main "${POSTGRES_DB:-konote}"
swap audit "${AUDIT_POSTGRES_DB:-konote_audit}"
echo "  Both databases are restored. The ones they replaced are kept as replaced_$NOW."
