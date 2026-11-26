#!/usr/bin/env bash
# A separate ERPNext site for the agent-loop cost benchmark, so trials never touch the site you work in.
# Same Docker bench; its own site (loadtest.localhost), its own nginx on :8082 and its own $EAT_DATA_DIR.
# Modelled on demo/video/agent-site.sh. Idempotent: creates what's missing, migrates the latest QBO
# sandbox snapshot into it, provisions the agent user, and backs the result up once.
#   bench/site.sh            # set up (or check) the site and start its nginx
#   bench/site.sh seed       # once: restore the migrated state, post a year of bank history
#                            # (bench/seed_history.py), and back that up as the trials' starting point
#   bench/site.sh restore    # back to the seeded state, for the next trial: restore, migrate, and the
#                            # background queue off (EAT_LOADTEST_QUEUE=1 bench/site.sh restore turns it on)
#   bench/site.sh stop       # remove the nginx container (the site and its backup stay)
set -euo pipefail
cd "$(dirname "$0")/.."
SITE=loadtest.localhost PORT=${EAT_LOADTEST_PORT:-8082} CONTAINER=eat-loadtest-frontend
DATA=${EAT_LOADTEST_DATA_DIR:-$HOME/.local/share/eat-loadtest}
SRC=${EAT_SOURCE_DATA_DIR:-$HOME/.local/share/eat}
DBPW=${EAT_DB_ROOT_PASSWORD:-admin}
BACKUP=/home/frappe/frappe-bench/sites/$SITE/private/migrated.sql.gz
SEEDED=/home/frappe/frappe-bench/sites/$SITE/private/seeded.sql.gz
dc() { docker compose -f docker/compose.yml "$@"; }

restore_from() {
  dc exec -T backend bench --site "$SITE" restore "$1" --db-root-password "$DBPW" --force > /dev/null
  # The backups predate the bank queue's fields and indexes: migrate brings the schema up to the app.
  dc exec -T backend bench --site "$SITE" migrate > /dev/null
  # The background queue (import hook and 15-minute sweep) stays off unless asked for, so a trial's
  # rules engine runs once, when trial.py calls it. EAT_LOADTEST_QUEUE=1 turns it on.
  dc exec -T backend bench --site "$SITE" set-config agent_tools_queue_enabled "${EAT_LOADTEST_QUEUE:-0}" > /dev/null
  dc exec -T backend bench --site "$SITE" clear-cache
}

case "${1:-}" in
  restore)
    restore_from "$SEEDED"
    echo "$SITE restored to its seeded state"
    exit 0 ;;
  seed)
    restore_from "$BACKUP"
    EAT_DATA_DIR=$DATA EAT_ERP_URL=http://127.0.0.1:$PORT EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin \
      uv run python bench/seed_history.py
    dc exec -T backend bench --site "$SITE" backup
    dc exec -T backend bash -c "cp \$(ls -t sites/$SITE/private/backups/*-database.sql.gz | head -1) $SEEDED"
    echo "$SITE seeded and backed up"
    exit 0 ;;
  stop)
    docker rm -f "$CONTAINER" > /dev/null 2>&1 || true
    echo "nginx for $SITE removed; the site and its backup are kept"
    exit 0 ;;
esac

if ! dc exec -T backend test -d "sites/$SITE"; then
  # No --set-default: demo.localhost stays the bench default.
  dc exec -T backend bench new-site "$SITE" --mariadb-user-host-login-scope='%' --admin-password=admin \
    --db-root-username=root --db-root-password="$DBPW" --install-app erpnext --install-app agent_tools
  dc exec -T backend bench --site "$SITE" execute frappe.utils.password.get_encryption_key > /dev/null
fi

if ! docker start "$CONTAINER" > /dev/null 2>&1; then
  dc run -d --no-deps --name "$CONTAINER" -p "127.0.0.1:$PORT:8080" -e FRAPPE_SITE_NAME_HEADER="$SITE" frontend
fi
until curl -sf -o /dev/null "http://127.0.0.1:$PORT/api/method/frappe.ping"; do sleep 1; done

if dc exec -T backend test -f "$BACKUP"; then
  echo "Ready: http://127.0.0.1:$PORT (Administrator / admin), EAT_DATA_DIR=$DATA"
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
# The agent key goes into the backup, so every restored trial can use $DATA/agent.json unchanged.
uv run eat agent provision

dc exec -T backend bench --site "$SITE" backup
dc exec -T backend bash -c "cp \$(ls -t sites/$SITE/private/backups/*-database.sql.gz | head -1) $BACKUP"
echo "Ready: http://127.0.0.1:$PORT (Administrator / admin), EAT_DATA_DIR=$DATA"
