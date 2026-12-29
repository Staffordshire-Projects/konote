#!/bin/bash
# ==============================================================================
# KoNote — move to a newer release, and go back by itself if it does not work
# ==============================================================================
# Run on the server:
#
#   sudo /opt/konote/scripts/update-konote.sh            the newest release
#   sudo /opt/konote/scripts/update-konote.sh v1.2.0     a release you choose
#   sudo /opt/konote/scripts/update-konote.sh --check    only say if there is one
#
# KoNote is closed for a few minutes. Nothing entered before that is lost,
# whether the update works or not.
set -euo pipefail

# Work from a copy: the update replaces this file while it runs
if [ -z "${KONOTE_UPDATE_DIR:-}" ]; then
    KONOTE_UPDATE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
    COPY="$(mktemp)"
    cp "$0" "$COPY"
    export KONOTE_UPDATE_DIR
    exec bash "$COPY" "$@"
fi
trap 'rm -f "$0"' EXIT
cd "$KONOTE_UPDATE_DIR"

stop() { echo ""; echo "$1"; exit 1; }

[ -f .env ] && [ -d .git ] || stop "KoNote is not installed in $KONOTE_UPDATE_DIR."
[ -w .env ] || stop "Run this with sudo."
exec 9> .git/konote-update.lock
flock -n 9 || stop "Another update is running."

# --- Which release? -----------------------------------------------------------

git fetch --quiet --tags origin || stop "GitHub could not be reached. Nothing was changed."
RELEASES=$(git tag --list 'v*' --sort=-v:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || true)
[ -n "$RELEASES" ] || stop "No numbered release has been published yet. Nothing was changed."

setting() { sed -n "s/^$1=//p" .env | tail -1; }
OLD_COMMIT=$(git rev-parse HEAD)
OLD_NAME=$(setting KONOTE_RELEASE)
OLD_NAME="${OLD_NAME:-$(git rev-parse --short HEAD)}"
CHECK_ONLY=false
if [ "${1:-}" = --check ]; then CHECK_ONLY=true; shift; fi
NEW="${1:-$(echo "$RELEASES" | head -1)}"
echo "$RELEASES" | grep -qx -- "$NEW" || stop "There is no release called $NEW. Nothing was changed."
NEW_COMMIT=$(git rev-parse "$NEW^{commit}")

if [ "$NEW" = "$(setting KONOTE_RELEASE)" ] && [ "$NEW_COMMIT" = "$OLD_COMMIT" ]; then
    echo "KoNote is up to date ($NEW)."
    exit 0
fi
# Database changes only go forward, so an older release could not read the data
git merge-base --is-ancestor "$OLD_COMMIT" "$NEW_COMMIT" \
    || stop "This server runs $OLD_NAME, which is newer than $NEW. Nothing was changed."
echo "This server runs $OLD_NAME. Release $NEW is available."
[ "$CHECK_ONLY" = false ] || exit 0

# --- Get everything ready while KoNote is still open ---------------------------

FREE_MB=$(df -Pm . | awk 'NR == 2 { print $4 }')
[ "$FREE_MB" -ge 3000 ] || stop "Only $FREE_MB MB of disk is free, and an update needs 3,000. Nothing was changed."
docker compose exec -T ops true 2>/dev/null || stop "The backup service is not running. Start it with: sudo docker compose up -d"

NEXT=$(mktemp -d)
trap 'rm -rf "$0" "$NEXT"' EXIT
git archive "$NEW_COMMIT" | tar -x -C "$NEXT"
IMAGE=ghcr.io/staffordshire-projects/konote
echo "Downloading $NEW. KoNote stays open..."
if ! docker pull -q "$IMAGE:$NEW" >/dev/null 2>&1 || ! docker pull -q "$IMAGE-ops:$NEW" >/dev/null 2>&1; then
    echo "The ready-built version could not be downloaded, so it is being built here. This takes several minutes..."
    { docker build -q -t "$IMAGE:$NEW" "$NEXT" \
        && docker build -q --build-arg "KONOTE_VERSION=$NEW" -f "$NEXT/Dockerfile.ops" -t "$IMAGE-ops:$NEW" "$NEXT"; } >/dev/null \
        || stop "$NEW could not be built. Nothing was changed."
fi

# Security fixes for the databases and the web proxy, within the same major version
docker compose --progress quiet pull db audit_db caddy >/dev/null 2>&1 || true
cp -p .env .env.before-update

# --- Close KoNote and make a backup -------------------------------------------

# Finish even if the connection to the server drops. The log keeps the messages.
trap '' INT HUP
exec > >(tee -a /var/log/konote-update.log) 2>&1
echo "$(date '+%Y-%m-%d %H:%M'): $OLD_NAME to $NEW"

login_page() {
    [ "$(docker compose exec -T web curl -s -o /dev/null -w '%{http_code}' \
        -H 'X-Forwarded-Proto: https' http://localhost:8000/auth/login/ 2>/dev/null)" = 200 ]
}

wait_until_open() {
    local failures=0
    for _ in $(seq 1 100); do
        if login_page; then
            # The web proxy reads its settings only when it starts
            git diff --quiet "$OLD_COMMIT" "$NEW_COMMIT" -- Caddyfile || docker compose restart caddy >/dev/null 2>&1
            return 0
        fi
        # A version that cannot start is restarted again and again
        if [ "$(docker inspect --format '{{.RestartCount}}' "$(docker compose ps -aq web)" 2>/dev/null || echo 0)" -ge 3 ]; then
            failures=$((failures + 1))
            [ "$failures" -lt 3 ] || return 1
        fi
        sleep 3
    done
    return 1
}

newest_backup() { { ls backups 2>/dev/null || true; } | sed -n -E 's/^main_([0-9-]{10}_[0-9]{4})\.dump$/\1/p' | sort | tail -1; }

echo "Closing KoNote and making a backup..."
docker compose stop web >/dev/null 2>&1
STARTED=$(mktemp); touch "$STARTED"
docker compose exec -T ops /usr/local/bin/ops-backup.sh > "$NEXT.log" 2>&1 || true
STAMP=$(newest_backup)
if [ -z "$STAMP" ] || [ "backups/main_$STAMP.dump" -ot "$STARTED" ] || [ ! -s "backups/audit_$STAMP.dump" ]; then
    tail -5 "$NEXT.log"
    rm -f "$STARTED" "$NEXT.log"
    docker compose start web >/dev/null 2>&1
    stop "The backup did not work, so KoNote was not updated. It is open again as it was."
fi
grep -q "Off-server copies: sent" "$NEXT.log" || echo "  Note: this backup is only on this server."
rm -f "$STARTED" "$NEXT.log"

# --- Update -------------------------------------------------------------------

use_release() {
    local file
    file=$(mktemp .env.XXXXXX)
    grep -v -E '^(KONOTE_RELEASE|KONOTE_VERSION|COMPOSE_FILE)=' .env.before-update > "$file" || true
    [ -z "$(tail -c1 "$file")" ] || echo >> "$file"
    local compose
    compose=$(sed -n 's/^COMPOSE_FILE=//p' .env.before-update | tail -1)
    if [ -z "$compose" ]; then
        compose=docker-compose.yml
        [ ! -f docker-compose.override.yml ] || compose="$compose:docker-compose.override.yml"
    fi
    case ":$compose:" in *:docker-compose.release.yml:*) ;; *) compose="$compose:docker-compose.release.yml" ;; esac
    printf 'KONOTE_RELEASE=%s\nKONOTE_VERSION=%s\nCOMPOSE_FILE=%s\n' "$NEW" "$NEW" "$compose" >> "$file"
    chown --reference=.env.before-update "$file"; chmod 600 "$file"
    mv "$file" .env
}

go_back() {
    echo ""
    echo "$NEW did not work. Its last messages:"
    docker compose logs --no-log-prefix --tail 15 web 2>/dev/null | sed 's/^/  /' || true
    echo ""
    echo "Going back to $OLD_NAME..."
    docker compose stop web >/dev/null 2>&1 || true
    git checkout --quiet "$OLD_REF"
    mv .env.before-update .env
    docker compose up -d --no-build ops >/dev/null 2>&1
    docker compose exec -T ops /usr/local/bin/ops-restore.sh "$STAMP" || {
        echo "KoNote is closed. Put the backup back by hand: sudo $KONOTE_UPDATE_DIR/scripts/restore-backup.sh"
        exit 1
    }
    docker compose up -d --no-build >/dev/null 2>&1
    if ! wait_until_open; then
        echo "KoNote is closed, and $OLD_NAME did not open either. Your data is safe in backup $STAMP."
        echo "To see the reason: sudo docker compose logs --tail 40 web"
        exit 1
    fi
    docker compose exec -T ops /usr/local/bin/ops-drop-replaced.sh >/dev/null
    echo "KoNote is open again on $OLD_NAME, with everything that was entered before the update."
    echo "Please report the messages above: https://github.com/Staffordshire-Projects/konote/issues"
    exit 1
}

OLD_REF=$(git symbolic-ref --quiet --short HEAD || echo "$OLD_COMMIT")
echo "Updating. KoNote is closed for a few minutes..."
if ! git checkout --quiet "$NEW"; then
    docker compose start web >/dev/null 2>&1
    rm -f .env.before-update
    stop "A file on this server was changed by hand, as listed above. KoNote was not updated and is open again."
fi
use_release
docker compose --progress quiet up -d --no-build || go_back
wait_until_open || go_back
rm -f .env.before-update
# Remove the images of releases that are no longer used
docker images --format '{{.Repository}}:{{.Tag}}' | { grep -E "^$IMAGE(-ops)?:v" || true; } | { grep -v ":$NEW\$" || true; } \
    | xargs -r docker rmi >/dev/null 2>&1 || true

echo ""
echo "Done. KoNote is open on $NEW. Sign in and look at one participant's file."
