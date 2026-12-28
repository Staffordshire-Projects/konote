#!/bin/bash
# ==============================================================================
# KoNote Ops — Scheduled application tasks
# ==============================================================================
# Runs KoNote's own scheduled commands inside the web container of the same
# installation. Today that is one: permanently deleting client files whose
# approved deletion is due.
set -euo pipefail

# Load environment (cron runs without env vars on Alpine)
set -a; source "${OPS_ENV_FILE:-/etc/environment}"; set +a

alert() {
    echo "[$(date)] ERROR: $1"
    if [ -n "${ALERT_WEBHOOK_URL:-}" ]; then
        curl -s -m 10 -X POST "$ALERT_WEBHOOK_URL" -d "KoNote: $1" || true
    fi
}

# Find the web container of this installation, never another one on the server
PROJECT=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$(hostname)" 2>/dev/null || true)
WEB=""
if [ -n "$PROJECT" ]; then
    WEB=$(docker ps -q \
        --filter "label=com.docker.compose.project=${PROJECT}" \
        --filter "label=com.docker.compose.service=web" | head -n 1)
fi
if [ -z "$WEB" ]; then
    alert "Scheduled deletions did not run: the web container was not found."
    exit 1
fi

if ! docker exec "$WEB" python manage.py execute_pending_erasures; then
    alert "A scheduled deletion failed. See the web and ops container logs."
    exit 1
fi
