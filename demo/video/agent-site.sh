#!/usr/bin/env bash
# A separate ERPNext site for recording the agent demo, so the video never touches the site you work in.
# Same Docker bench; its own site (video.localhost), its own nginx on :8081 and its own $EAT_DATA_DIR.
# Idempotent: creates what's missing, migrates the latest QBO snapshot into it, and backs it up once.
#   demo/video/agent-site.sh                 # set up (or check) the site
#   demo/video/agent-site.sh restore         # back to the migrated state, for another take
# Then record:
#   EAT_DATA_DIR=~/.local/share/eat-video EAT_ERP_URL=http://127.0.0.1:8081 \
#     python3 demo/video/record.py demo/video/agent.cast.json env NO_PAUSE=1 demo/agent-demo.sh
# Screenshots: http://video.localhost:8081 (a different host from localhost:8080, so the two logins don't share a cookie).
set -euo pipefail
cd "$(dirname "$0")/../.."
SITE=video.localhost PORT=8081 CONTAINER=eat-video-frontend
DATA=${EAT_VIDEO_DATA_DIR:-$HOME/.local/share/eat-video}
SRC=${EAT_DATA_DIR:-$HOME/.local/share/eat}
DBPW=${EAT_DB_ROOT_PASSWORD:-admin}
dc() { docker compose -f docker/compose.yml "$@"; }

if [ "${1:-}" = restore ]; then
  dc exec -T backend bench --site "$SITE" restore "/home/frappe/frappe-bench/sites/$SITE/private/migrated.sql.gz" \
    --db-root-password "$DBPW" --force
  echo "$SITE restored to its migrated state"
  exit 0
fi

if ! dc exec -T backend test -d "sites/$SITE"; then
  dc exec -T backend bench new-site "$SITE" --mariadb-user-host-login-scope='%' --admin-password=admin \
    --db-root-username=root --db-root-password="$DBPW" --install-app erpnext --install-app agent_tools
  dc exec -T backend bench --site "$SITE" execute frappe.utils.password.get_encryption_key > /dev/null
fi

if ! docker start "$CONTAINER" > /dev/null 2>&1; then
  dc run -d --no-deps --name "$CONTAINER" -p "127.0.0.1:$PORT:8080" -e FRAPPE_SITE_NAME_HEADER="$SITE" frontend
fi
until curl -sf -o /dev/null "http://127.0.0.1:$PORT/api/method/frappe.ping"; do sleep 1; done

# Migrated once; after that, `restore` returns to that state (a demo run changes the books, so verify would differ).
if dc exec -T backend test -f "sites/$SITE/private/migrated.sql.gz"; then
  echo "Ready: http://video.localhost:$PORT (Administrator / admin), EAT_DATA_DIR=$DATA"
  exit 0
fi

# The latest snapshot only; this site's plan, journal and agent key stay in $DATA.
if [ ! -d "$DATA/snapshots" ]; then
  latest=$(ls -d "$SRC"/snapshots/*/*/ | sort | tail -1); latest=${latest%/}  # BSD cp copies a dir/'s contents
  realm=$(basename "$(dirname "$latest")")
  mkdir -p "$DATA/snapshots/$realm"
  cp -R "$latest" "$DATA/snapshots/$realm/"
fi
export EAT_DATA_DIR=$DATA EAT_ERP_URL=http://127.0.0.1:$PORT EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin
uv run eat migrate plan
uv run eat migrate apply
uv run eat migrate verify

# Kept under its own name, so `restore` never picks up a later (scheduled) backup.
dc exec -T backend bench --site "$SITE" backup
dc exec -T backend bash -c "cp \$(ls -t sites/$SITE/private/backups/*-database.sql.gz | head -1) sites/$SITE/private/migrated.sql.gz"
echo "Ready: http://video.localhost:$PORT (Administrator / admin), EAT_DATA_DIR=$DATA"
