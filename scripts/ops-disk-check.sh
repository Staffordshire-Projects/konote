#!/bin/bash
# ==============================================================================
# KoNote Ops — Disk Usage Check
# ==============================================================================
# Alerts when disk usage exceeds threshold. Runs hourly via ops sidecar cron.
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"


THRESHOLD="${DISK_THRESHOLD:-80}"
USAGE=$(df / | tail -1 | awk '{print $5}' | tr -d '%')

if [ "$USAGE" -gt "$THRESHOLD" ]; then
    alert "the server disk is ${USAGE}% full (limit ${THRESHOLD}%). KoNote is still working."
else
    echo "$(date): Disk usage at ${USAGE}% -- OK"
fi
