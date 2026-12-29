#!/bin/bash
# ==============================================================================
# KoNote — keep an encrypted copy of every backup away from this server
# ==============================================================================
# Run on the server, once KoNote is installed:
#
#   sudo /opt/konote/scripts/setup-offsite-backup.sh
#
# First create the storage in the OVHcloud control panel. The steps are in
# docs/install-konote.md, "Storage for backups".
#
# This script asks for the storage details, makes a backup key, saves the
# settings in .env, then makes a backup and copies it off the server as a test.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { echo "No .env file here. Install KoNote first."; exit 1; }
[ -w .env ] || { echo "Run this with sudo."; exit 1; }
[ -t 0 ] || { echo "Run this in a terminal: it asks questions."; exit 1; }

ask() {  # ask VARIABLE "Question" [hidden]
    local value=""
    while [[ ! "$value" =~ ^[A-Za-z0-9./:_=+-]+$ ]]; do
        if [ "${3:-}" = hidden ]; then read -r -s -p "$2: " value; echo ""; else read -r -p "$2: " value; fi
        value="${value//[[:space:]]/}"
    done
    printf -v "$1" '%s' "$value"
}

echo ""
echo "Off-server backups"
echo "=================="
echo "Where is the storage?"
echo "  1) Beauharnois, Québec"
echo "  2) Toronto, Ontario (better if your server is in Beauharnois)"
while [[ "${PLACE:-}" != 1 && "${PLACE:-}" != 2 ]]; do read -r -p "Type 1 or 2: " PLACE; done
if [ "$PLACE" = 1 ]; then ENDPOINT=https://s3.bhs.io.cloud.ovh.net; else ENDPOINT=https://s3.ca-east-tor.io.cloud.ovh.net; fi
ask BUCKET "Name of the storage container"
ask ACCESS "Access key of the storage user"
ask SECRET "Secret key of the storage user (not shown as you type)" hidden

PUBLIC=$(sed -n 's/^BACKUP_PUBLIC_KEY=//p' .env | tail -1)
if [ -n "$PUBLIC" ]; then
    echo ""
    echo "Keeping the backup key made earlier. The copy you saved still opens the backups."
else
    # The secret half is shown once and never written to this server
    PAIR=$(docker compose exec -T ops age-keygen 2>/dev/null)
    PUBLIC=$(printf '%s\n' "$PAIR" | sed -n 's/^# public key: //p')
    PRIVATE=$(printf '%s\n' "$PAIR" | grep '^AGE-SECRET-KEY-' || true)
    [ -n "$PUBLIC" ] && [ -n "$PRIVATE" ] || { echo "Could not make a backup key. Is the ops container running?"; exit 1; }
    echo ""
    echo "YOUR BACKUP KEY"
    echo ""
    echo "  $PRIVATE"
    echo ""
    echo "Save it now in your password manager, and print a copy for a second person."
    echo "It is not kept on this server. Without it nobody can open the off-server copies."
    echo "You also need the encryption key you saved when KoNote was installed."
    echo ""
    while [ "${TYPED:-}" != "${PRIVATE: -6}" ]; do
        read -r -p "To show that you saved it, type its last 6 characters: " TYPED
        TYPED=$(echo "$TYPED" | tr '[:lower:]' '[:upper:]' | tr -d '[:space:]')
    done
fi

NEW_ENV=$(mktemp .env.XXXXXX)
grep -v -E '^(BACKUP_S3_(ENDPOINT|REGION|BUCKET|ACCESS_KEY|SECRET_KEY)|BACKUP_PUBLIC_KEY)=' .env > "$NEW_ENV" || true
cat >> "$NEW_ENV" <<SETTINGS
BACKUP_S3_ENDPOINT=${ENDPOINT}
BACKUP_S3_BUCKET=${BUCKET}
BACKUP_S3_ACCESS_KEY=${ACCESS}
BACKUP_S3_SECRET_KEY=${SECRET}
BACKUP_PUBLIC_KEY=${PUBLIC}
SETTINGS
chown --reference=.env "$NEW_ENV"; chmod 600 "$NEW_ENV"
mv "$NEW_ENV" .env

echo ""
echo "Settings saved. Making a backup and copying it off the server..."
docker compose up -d ops
if docker compose exec -T ops /usr/local/bin/ops-backup.sh; then
    echo ""
    echo "Done. Every nightly backup is now also copied to ${BUCKET}."
else
    echo ""
    echo "The test copy did not work. Check the storage details, then run this script again."
    exit 1
fi
