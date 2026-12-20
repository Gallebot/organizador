#!/bin/sh
# Respaldo diario consistente de la base (cron: 0 3 * * * /opt/organizador/deploy/backup.sh)
# Conserva 30 copias. Copie /var/backups/organizador a otro equipo/disco cifrado.
set -e
export ORGANIZADOR_DATA_DIR=/var/lib/organizador
DEST=/var/backups/organizador
mkdir -p "$DEST"
cd /opt/organizador
.venv/bin/python manage.py backup "$DEST"
ls -1t "$DEST"/organizador-*.db | tail -n +31 | xargs -r rm --
