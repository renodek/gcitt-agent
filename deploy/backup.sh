#!/usr/bin/env bash
# Sauvegarde quotidienne de la base (à placer en cron : 0 2 * * * /opt/gcitt-agent/deploy/backup.sh)
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$DIR/backups"
sqlite3 "$DIR/data/gcitt.db" ".backup '$DIR/backups/gcitt-$(date +%F).db'"
find "$DIR/backups" -name 'gcitt-*.db' -mtime +30 -delete
