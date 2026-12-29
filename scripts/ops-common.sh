# ==============================================================================
# KoNote Ops — shared by the other ops scripts (sourced, not run)
# ==============================================================================
# Load environment (cron runs without env vars on Alpine)
set -a; source "${OPS_ENV_FILE:-/etc/environment}"; set +a

BACKUP_DIR="${BACKUP_DIR:-/backups}"

# Tell a person that something is wrong, in every way that is set up.
# Messages must never contain participant information.
alert() {
    local msg="KoNote (${DOMAIN:-unknown site}): $1"
    echo "[$(date)] ALERT: $msg"
    if [ -n "${ALERT_WEBHOOK_URL:-}" ]; then
        curl -sS -m 10 -X POST "$ALERT_WEBHOOK_URL" -d "$msg" >/dev/null || echo "  Alert address could not be reached."
    fi
    # Marks the backup check as failed, so the service behind it sends its alert
    if [ -n "${HEALTHCHECK_PING_URL:-}" ]; then
        curl -sS -m 10 --retry 2 --data-raw "$msg" "${HEALTHCHECK_PING_URL%/}/fail" >/dev/null || echo "  Alert service could not be reached."
    fi
    local to="${OPS_ALERT_TO:-${OPS_HEALTH_REPORT_TO:-}}"
    if [ -n "$to" ] && [ -n "${EMAIL_HOST:-}" ]; then
        printf 'To: %s\nFrom: %s\nSubject: [KoNote] Problem at %s\nContent-Type: text/plain; charset=UTF-8\n\n%s\n' \
            "$to" "${DEFAULT_FROM_EMAIL:-KoNote <noreply@konote.app>}" "${DOMAIN:-unknown site}" "$msg" \
            | msmtp -t || echo "  Alert email could not be sent."
    fi
}

# Alert if the script stops for any reason other than success. An exit trap
# also catches failures inside functions, which an ERR trap does not.
alert_on_failure() {
    FAILURE_MESSAGE="$1"
    trap '_status=$?; if [ "$_status" -ne 0 ]; then alert "$FAILURE_MESSAGE"; fi; if declare -F cleanup >/dev/null; then cleanup; fi; exit "$_status"' EXIT
}

# SQL that lists every table with its number of records
COUNT_SQL="SELECT format('SELECT %L, count(*) FROM %I.%I;', n.nspname || '.' || c.relname, n.nspname, c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema'
ORDER BY n.nspname COLLATE \"C\", c.relname COLLATE \"C\" \\gexec"

# --- Copies kept away from this server ---------------------------------------

offsite_configured() {
    [ -n "${BACKUP_S3_ENDPOINT:-}${BACKUP_S3_BUCKET:-}${BACKUP_S3_ACCESS_KEY:-}${BACKUP_S3_SECRET_KEY:-}" ]
}

# Encrypt a file with the backup key and send it to storage. The server holds
# only the public half of the backup key, so it cannot open the copies.
send_offsite() {
    local file="$1" name="$2" region locked md5 name_missing
    for name_missing in BACKUP_S3_ENDPOINT BACKUP_S3_BUCKET BACKUP_S3_ACCESS_KEY BACKUP_S3_SECRET_KEY BACKUP_PUBLIC_KEY; do
        if [ -z "${!name_missing:-}" ]; then
            echo "  ERROR: ${name_missing} is not set."
            return 1
        fi
    done
    # https://s3.bhs.io.cloud.ovh.net -> bhs
    region="${BACKUP_S3_REGION:-$(echo "$BACKUP_S3_ENDPOINT" | sed -E 's#^https?://[^.]+\.([^.]+)\..*#\1#')}"
    locked="$(mktemp)"
    age -r "$BACKUP_PUBLIC_KEY" "$file" > "$locked" || { rm -f "$locked"; return 1; }
    # The storage service refuses the file if it does not match this checksum
    md5="$(printf '%b' "$(md5sum "$locked" | cut -c1-32 | sed 's/../\\x&/g')" | base64)"
    # The password goes in on standard input, so it is not in the process list
    if ! printf 'user = "%s:%s"\n' "$BACKUP_S3_ACCESS_KEY" "$BACKUP_S3_SECRET_KEY" | curl -K - \
        -sS --fail-with-body --retry 3 --retry-delay 20 --connect-timeout 20 \
        --aws-sigv4 "aws:amz:${region}:s3" -H "Content-MD5: ${md5}" \
        -T "$locked" "${BACKUP_S3_ENDPOINT%/}/${BACKUP_S3_BUCKET}/${name}"; then
        rm -f "$locked"
        return 1
    fi
    rm -f "$locked"
}
