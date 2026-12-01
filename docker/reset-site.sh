#!/usr/bin/env bash
# Drop the local site and create it again, empty. Local development only.
set -euo pipefail
cd "$(dirname "$0")"
SITE=${EAT_SITE:-demo.localhost}
docker compose exec -T backend bench drop-site "$SITE" --force --no-backup --db-root-password "${EAT_DB_ROOT_PASSWORD:-admin}"
docker compose up -d --force-recreate create-site
docker compose wait create-site
docker compose restart backend queue scheduler >/dev/null
rm -f "${EAT_DATA_DIR:-$HOME/.local/share/eat}"/runs/*/*/journal.json "${EAT_DATA_DIR:-$HOME/.local/share/eat}"/runs/*/*/journal-localhost_8080.json
echo "Site $SITE recreated."
