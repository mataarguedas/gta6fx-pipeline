#!/usr/bin/env bash
# Daily Postgres backup (PRD §8.3): pg_dump custom format, keep the newest $KEEP files.
# Raw Parquet under /srv/gta6fx/raw remains the disaster-recovery source.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${GTA6FX_BACKUP_DIR:-${GTA6FX_BASE:-/srv/gta6fx}/backups}"
KEEP="${GTA6FX_BACKUP_KEEP:-7}"

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
out="$BACKUP_DIR/gta6fx-$stamp.dump"
tmp="$out.partial"

"$HERE/compose.sh" up -d --wait db
"$HERE/compose.sh" exec -T db pg_dump -Fc -U gta6fx -d gta6fx >"$tmp"
# A dump that pg_restore cannot list is not a backup.
"$HERE/compose.sh" exec -T db pg_restore --list >/dev/null <"$tmp"
mv "$tmp" "$out"
chmod 600 "$out"
echo "backup written: $out ($(du -h "$out" | cut -f1))"

# Prune: newest $KEEP stay.
# File names sort by UTC timestamp, so reverse name order is newest first.
for old in $(cd "$BACKUP_DIR" && printf '%s\n' gta6fx-*.dump | sort -r | tail -n +"$((KEEP + 1))"); do
  rm -f -- "${BACKUP_DIR:?}/$old"
  echo "pruned: $old"
done
