#!/bin/bash
# ==============================================================================
# KoNote Ops — Can staff open the site?
# ==============================================================================
# Every five minutes this opens the login page at its public address, the way a
# browser does, and tells an outside service that it worked. That service alerts
# when it stops hearing, so a dead server, a stopped site and an expired
# certificate are all noticed.
#
#   ops-site-check.sh                the check above
#   ops-site-check.sh certificate    alert if the certificate ends within 14 days
set -euo pipefail
source "$(dirname "$0")/ops-common.sh"

URL="https://${DOMAIN:-localhost}/auth/login/"

if [ "${1:-}" = certificate ]; then
    ENDS=$(curl -sS -m 20 -o /dev/null -w '%{certs}' "$URL" 2>/dev/null | sed -n 's/^Expire date://Ip' | head -1 || true)
    if [ -z "$ENDS" ]; then echo "[$(date)] The certificate date could not be read."; exit 0; fi
    DAYS=$(( ($(date -d "$ENDS" +%s) - $(date +%s)) / 86400 ))
    if [ "$DAYS" -lt 14 ]; then
        alert "the security certificate has not renewed. The site will stop opening in $DAYS days."
    else
        echo "[$(date)] Certificate: $DAYS days left"
    fi
    exit 0
fi

[ -n "${SITE_CHECK_PING_URL:-}" ] || exit 0
CODE=$(curl -sS -m 20 -o /dev/null -w '%{http_code}' "$URL" 2>/dev/null || true)
if [ "$CODE" = 200 ]; then
    curl -sS -m 10 --retry 2 "$SITE_CHECK_PING_URL" >/dev/null || echo "[$(date)] The alert service could not be reached."
else
    echo "[$(date)] The login page did not open (${CODE:-no answer})."
fi
