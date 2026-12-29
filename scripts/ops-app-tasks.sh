#!/bin/bash
# ==============================================================================
# KoNote Ops — Scheduled application tasks
# ==============================================================================
# Runs KoNote's own scheduled commands inside the web container of the same
# installation: permanently deleting client files whose approved deletion is
# due, and deleting old note drafts.
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

# Find the web container of this installation, never another one on the server
PROJECT=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$(hostname)" 2>/dev/null || true)
WEB=""
if [ -n "$PROJECT" ]; then
    WEB=$(docker ps -q \
        --filter "label=com.docker.compose.project=${PROJECT}" \
        --filter "label=com.docker.compose.service=web" | head -n 1)
fi
if [ -z "$WEB" ]; then
    alert "scheduled deletions did not run: the web container was not found."
    exit 1
fi

if ! docker exec "$WEB" python manage.py execute_pending_erasures; then
    alert "a scheduled deletion failed. See the web and ops container logs."
    exit 1
fi

if ! docker exec "$WEB" python manage.py delete_old_drafts; then
    alert "old note drafts could not be deleted. See the web and ops container logs."
    exit 1
fi
