#!/bin/bash
# ==============================================================================
# KoNote — put a backup back
# ==============================================================================
# Run on the server:
#
#   sudo /opt/konote/scripts/restore-backup.sh
#
# It lists the backups in the backups folder and asks which one to use. To use
# an off-server copy, download both files (main_... and audit_...) into that
# folder first.
#
# On a new server: install KoNote, then put the FIELD_ENCRYPTION_KEY and
# EMAIL_HASH_KEY you saved from the old server in .env before running this.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -w .env ] || { echo "Run this with sudo, on a server where KoNote is installed."; exit 1; }
[ -t 0 ] || { echo "Run this in a terminal: it asks questions."; exit 1; }

echo ""
echo "Backups in $(pwd)/backups:"
STAMPS=$(ls backups 2>/dev/null | sed -n -E 's/^main_([0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4})\.dump(\.age)?$/\1/p' | sort -u)
[ -n "$STAMPS" ] || { echo "  none"; exit 1; }
printf '%s\n' "$STAMPS" | tail -40 | sed 's/^/  /'
echo ""
while ! printf '%s\n' "$STAMPS" | grep -qx "${STAMP:-}"; do read -r -p "Type the date and time of the one to use: " STAMP; done

BACKUP_SECRET_KEY=""
if [ ! -f "backups/main_$STAMP.dump" ] || [ ! -f "backups/audit_$STAMP.dump" ]; then
    read -r -s -p "This copy is encrypted. Paste your backup key (AGE-SECRET-KEY-..., not shown): " BACKUP_SECRET_KEY; echo ""
fi

echo ""
echo "Everything entered in KoNote after $STAMP will disappear from the site."
read -r -p "Type RESTORE to go ahead: " ANSWER
[ "$ANSWER" = RESTORE ] || { echo "Nothing was changed."; exit 1; }

docker compose stop web
export BACKUP_SECRET_KEY
if ! docker compose exec -T -e BACKUP_SECRET_KEY ops /usr/local/bin/ops-restore.sh "$STAMP"; then
    echo ""
    echo "The restore did not finish."
    echo "KoNote is stopped. To open it again as it was: sudo docker compose up -d"
    exit 1
fi

# "up", not "start": only "up" reads changes made to .env
docker compose up -d
echo "Waiting for KoNote to open..."
for _ in $(seq 1 60); do
    if docker compose exec -T web curl -sf http://localhost:8000/health/ >/dev/null 2>&1; then
        echo ""
        echo "KoNote is open again. Sign in and check that participants' names are readable."
        echo "Then delete the databases this replaced:"
        echo "  sudo docker compose exec ops /usr/local/bin/ops-drop-replaced.sh"
        exit 0
    fi
    sleep 5
done
echo ""
echo "KoNote did not open. The usual cause is that FIELD_ENCRYPTION_KEY in .env is not"
echo "the key this backup was made with. Correct it, then run: sudo docker compose up -d"
echo "To see the reason: sudo docker compose logs --tail 40 web"
exit 1
