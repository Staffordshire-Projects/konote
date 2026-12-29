#!/bin/bash
# ==============================================================================
# KoNote — set up a new server
# ==============================================================================
# Run on a new Ubuntu 24.04 server. The steps before and after are in
# docs/install-konote.md.
#
#   curl -fsSLO https://raw.githubusercontent.com/Staffordshire-Projects/konote/main/scripts/install.sh
#   sudo bash install.sh
#
# It asks for one thing, the web address, and then gives you a private link.
# The rest happens on that web page. If anything stops, run it again: it
# carries on and keeps the keys.
set -euo pipefail

DIR=/opt/konote
REPO="${KONOTE_REPO:-https://github.com/Staffordshire-Projects/konote.git}"
PORT=8765
stop() { echo ""; echo "$1"; exit 1; }

[ "$(id -u)" = 0 ] || stop "Run this with sudo: sudo bash install.sh"
[ -t 0 ] || stop "Run this in a terminal. Download it first, then: sudo bash install.sh"
. /etc/os-release
[ "${ID:-}" = ubuntu ] || stop "This needs a server with Ubuntu 24.04. This one has ${PRETTY_NAME:-another system}."
if [ -f "$DIR/.env" ] && [ ! -f "$DIR/.setup.json" ]; then
    stop "KoNote is already installed here. To update it: sudo $DIR/scripts/update-konote.sh"
fi

MEMORY=$(awk '/MemTotal/ { print int($2 / 1024) }' /proc/meminfo)
FREE=$(df -Pm / | awk 'NR == 2 { print $4 }')
[ "$MEMORY" -ge 3500 ] || stop "This server has $MEMORY MB of memory. KoNote needs 4 GB."
[ "$FREE" -ge 15000 ] || stop "Only $FREE MB of disk is free. KoNote needs at least 15,000."

# --- The web address ----------------------------------------------------------

echo ""
echo "Setting up KoNote"
echo "================="
DOMAIN=$(sed -n 's/^DOMAIN=//p' "$DIR/.env" 2>/dev/null || true)
while [[ ! "$DOMAIN" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ && "$DOMAIN" != localhost ]]; do
    echo "What web address will staff use? For example: konote.youragency.ca"
    read -r -p "Web address: " DOMAIN
    DOMAIN=$(echo "$DOMAIN" | tr '[:upper:]' '[:lower:]' | sed -E 's#^https?://##; s#/.*$##; s/[[:space:]]//g')
done
MINE=" $(hostname -I) "
while [ "$DOMAIN" != localhost ]; do
    # "ahostsv4" asks for the same address that a browser would use
    FOUND=$(getent ahostsv4 "$DOMAIN" | awk '{ print $1; exit }' || true)
    if [ -n "$FOUND" ] && [[ "$MINE" == *" $FOUND "* ]]; then break; fi
    echo ""
    if [ -z "$FOUND" ]; then echo "$DOMAIN does not lead anywhere yet."; else echo "$DOMAIN leads to $FOUND, which is not this server."; fi
    echo "Whoever manages your web address must add this record:"
    echo "  Type A, name $DOMAIN, value $(echo "$MINE" | tr ' ' '\n' | grep -m1 '\.')"
    echo "A new record can take from a few minutes to a few hours to work."
    read -r -p "Press Enter to check again, or Ctrl+C to stop and come back later. " _
done

# --- What KoNote runs on ------------------------------------------------------

echo ""
echo "Installing what KoNote runs on. This takes a few minutes..."
export DEBIAN_FRONTEND=noninteractive
LOG=/var/log/konote-setup.log
prepare() {
    apt-get update -q &&
    # Docker from Ubuntu itself, so Ubuntu's automatic security updates cover it
    apt-get install -y -q docker.io docker-buildx docker-compose-v2 git python3 ufw unattended-upgrades openssl &&
    # The first rule keeps this connection open. Without it, do not go on.
    ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
}
prepare >> "$LOG" 2>&1 || stop "That did not work. The reason is at the end of $LOG"
for _ in 1 2 3 4 5 6; do ! docker info >/dev/null 2>&1 || break; sleep 5; done
docker info >/dev/null 2>&1 || stop "Docker does not run on this kind of server. At OVHcloud, choose an ordinary VPS, not a Local Zone."

# --- KoNote -------------------------------------------------------------------

if [ ! -d "$DIR/.git" ]; then
    git clone -q "$REPO" "$DIR" || stop "KoNote could not be downloaded."
    RELEASE=$(git -C "$DIR" tag --list 'v*' --sort=-v:refname | grep -E -m1 '^v[0-9]+\.[0-9]+\.[0-9]+$' || true)
    [ -z "$RELEASE" ] || git -C "$DIR" checkout -q "$RELEASE"
fi

# --- The setup page -----------------------------------------------------------

# Stop a setup page left over from an earlier try
[ ! -f /run/konote-setup.pid ] || kill "$(cat /run/konote-setup.pid)" 2>/dev/null || true
docker rm -f konote-setup >/dev/null 2>&1 || true

CODE=$(openssl rand -hex 16)
KONOTE_SETUP_CODE="$CODE" setsid nohup python3 "$DIR/scripts/setup_page.py" "$DOMAIN" "$PORT" >> "$LOG" 2>&1 < /dev/null &
echo $! > /run/konote-setup.pid
# The same storage that KoNote uses later, so the security certificate is kept
docker volume inspect konote_caddy_data >/dev/null 2>&1 || docker volume create \
    --label com.docker.compose.project=konote --label com.docker.compose.volume=caddy_data konote_caddy_data >/dev/null
docker run -d --name konote-setup --network host -v konote_caddy_data:/data caddy:2-alpine \
    caddy reverse-proxy --from "$DOMAIN" --to "127.0.0.1:$PORT" >> "$LOG" 2>&1 \
    || stop "The setup page could not start. The reason is at the end of $LOG"

echo ""
echo "Now open this private link in your browser. Do not share it."
echo ""
echo "  https://$DOMAIN/setup/$CODE"
echo ""
echo "If the browser warns about security, wait one minute and reload."
echo "You can close this window. The link stops working when setup is finished."
