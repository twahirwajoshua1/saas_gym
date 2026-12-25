#!/usr/bin/env bash
# Makes a backup of the database, for the Linux server the platform runs on.
#
#   scripts/backup.sh                     uses DATABASE_URL from the .env file
#   BACKUP_DIR=/var/backups/gymos scripts/backup.sh
#
# Writes one file per run, named with the date and time, and deletes backups
# older than KEEP_DAYS (30 by default). Also keeps one a week for 8 weeks
# (weekly/) and one a month for 12 months (monthly/), decision 0076. Run it
# every night (see docs/operations.md) and copy the folder to a second place,
# locked with "python manage.py backup_file lock". A failure is emailed.
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ -z "${DATABASE_URL:-}" && -f .env ]]; then
  DATABASE_URL="$(grep -E '^DATABASE_URL=' .env | cut -d= -f2-)"
fi
: "${DATABASE_URL:?DATABASE_URL is not set}"

BACKUP_DIR="${BACKUP_DIR:-backups}"
KEEP_DAYS="${KEEP_DAYS:-30}"
mkdir -p "$BACKUP_DIR"
file="$BACKUP_DIR/gymos-$(date +%Y-%m-%d-%H%M%S).dump"

# Custom format: compressed, and restores tables, rules and functions together.
record() { .venv/bin/python manage.py record_backup --step backup "$@" >/dev/null || true; }
trap 'record --failed "BACKUP FAILED (see the backup log)"' ERR

pg_dump --format=custom --no-password --file="$file.partial" "$DATABASE_URL"
mv "$file.partial" "$file"

# A backup that cannot be read is worse than none: check it lists its contents.
pg_restore --list "$file" > /dev/null

find "$BACKUP_DIR" -maxdepth 1 -name 'gymos-*.dump' -mtime +"$KEEP_DAYS" -delete

# One a week (named by its Monday) and one a month, kept longer.
mkdir -p "$BACKUP_DIR/weekly" "$BACKUP_DIR/monthly"
monday="$(date -d "today - $(( $(date +%u) - 1 )) days" +%F)"
for kept in "weekly/gymos-week-of-$monday.dump" "monthly/gymos-month-$(date +%Y-%m).dump"; do
  [[ -e "$BACKUP_DIR/$kept" ]] || cp -p "$file" "$BACKUP_DIR/$kept"
done
find "$BACKUP_DIR/weekly" -name 'gymos-*.dump' -mtime +56 -delete
find "$BACKUP_DIR/monthly" -name 'gymos-*.dump' -mtime +366 -delete

done="Backup written: $(basename "$file") ($(du -h "$file" | cut -f1))"
record --ok "$done"
echo "$done"
