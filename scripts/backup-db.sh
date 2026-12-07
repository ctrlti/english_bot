#!/usr/bin/env bash
# Daily copy of the bot database on the server, run by cron. Keeps the last 14 days.
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
CONTAINER="${CONTAINER:-english-bot}"

mkdir -p "$BACKUP_DIR"
file="$BACKUP_DIR/english_$(date +%F_%H%M).db"

# sqlite's backup API gives a consistent copy while the bot is running
docker exec "$CONTAINER" python -c "
import sqlite3
src = sqlite3.connect('/var/lib/english-bot/english.db')
dst = sqlite3.connect('/var/lib/english-bot/backup.db')
src.backup(dst)
dst.close()
assert sqlite3.connect('/var/lib/english-bot/backup.db').execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
"
docker cp "$CONTAINER:/var/lib/english-bot/backup.db" "$file"
gzip -f "$file"

find "$BACKUP_DIR" -name 'english_*.db.gz' -mtime +"$((KEEP_DAYS - 1))" -delete
echo "$(date '+%F %T') backup ok: $file.gz ($(du -h "$file.gz" | cut -f1))"
