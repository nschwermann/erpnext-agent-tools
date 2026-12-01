#!/usr/bin/env bash
# Boot the one-container ERPNext: fix the volume, write config, create or migrate the site,
# then run nginx, gunicorn and the worker, stopping the container when any of them exits.
#
# Environment:
#   SITE_NAME          the site, e.g. books.example.com (required)
#   DB_HOST, DB_PORT   MariaDB (DB_PORT defaults to 3306)
#   DB_ROOT_PASSWORD   only needed the first time, to create the site's database
#   ADMIN_PASSWORD     only used the first time, for Administrator
#                      Neither is read once the site exists: remove both from the service then.
#                      Either way they're unset before the processes start, so those never see them.
#   TICK_TOKEN         shared with the cron that calls agent_tools.tick.run
#   PORT               set by Railway (default 8080)
set -euo pipefail

BENCH=/home/frappe/frappe-bench
SITES=$BENCH/sites

if [[ $(id -u) == 0 ]]; then
  # Railway mounts the volume owned by root; everything else runs as frappe.
  mkdir -p "$SITES"
  chown -R frappe:root "$SITES"
  exec setpriv --reuid=1000 --regid=0 --clear-groups env HOME=/home/frappe "$0" "$@"
fi

# The container's stdout and stderr belong to root, and nginx reopens them through /dev/stdout
# and /dev/stderr for its logs, which frappe isn't allowed to do. Pass output through our own pipes.
exec > >(cat) 2> >(cat >&2)

: "${SITE_NAME:?set SITE_NAME}"
: "${DB_HOST:?set DB_HOST}"
export LISTEN_PORT=${PORT:-8080}
cd "$BENCH"

# A fresh volume is empty: give it what the image's sites/ held.
# The image decides the installed apps, so apps.txt is always the image's.
cp /home/frappe/sites-template/apps.txt "$SITES/apps.txt"
[[ -f $SITES/apps.json ]] || cp /home/frappe/sites-template/apps.json "$SITES/apps.json"

# Two small Redis instances, local only and in memory: no keepalives, so an idle container
# sends nothing. Both start empty on every wake.
# - cache: capped, evicts the least recently used key when full (Frappe refills it from the DB).
# - queue: never evicts, since that would drop jobs. Jobs still queued when the container stops
#   are lost; scheduled ones are queued again at the next tick.
redis_opts=(--bind 127.0.0.1 --save '' --appendonly no --tcp-keepalive 0 --databases 1 --dir /tmp --daemonize yes)
redis-server "${redis_opts[@]}" --port 13000 --logfile /tmp/redis-cache.log \
  --maxmemory "${REDIS_CACHE_MAXMEMORY:-48mb}" --maxmemory-policy allkeys-lru
redis-server "${redis_opts[@]}" --port 11000 --logfile /tmp/redis-queue.log \
  --maxmemory-policy noeviction

python3 - <<'EOF'
import json, os
path = os.path.join(os.environ.get("SITES", "/home/frappe/frappe-bench/sites"), "common_site_config.json")
conf = json.load(open(path)) if os.path.exists(path) else {}
conf.update({
    "db_host": os.environ["DB_HOST"],
    "db_port": int(os.environ.get("DB_PORT") or 3306),
    "redis_cache": "redis://127.0.0.1:13000",
    "redis_queue": "redis://127.0.0.1:11000",
    "redis_socketio": "redis://127.0.0.1:11000",
    "default_site": os.environ["SITE_NAME"],
    "agent_tools_request_tick": 1,
    # Frappe's Flow assistant server (~270 MB) starts itself on install and migrate unless a
    # process manager owns it. Nothing here uses it, so claim ownership and never start it.
    "flow_server_manager": "supervisor",
    # Hide the modules and jobs a bookkeeping site doesn't use (agent_tools/slim.py).
    "agent_tools_slim": 1,
})
if os.environ.get("TICK_TOKEN"):
    conf["agent_tools_tick_token"] = os.environ["TICK_TOKEN"]
json.dump(conf, open(path, "w"), indent=1)
EOF

# MariaDB may be asleep too: the first connection wakes it.
wait-for-it -t 180 "$DB_HOST:${DB_PORT:-3306}"

stamp=$SITES/$SITE_NAME/.image-version
if [[ ! -d $SITES/$SITE_NAME ]]; then
  : "${DB_ROOT_PASSWORD:?set DB_ROOT_PASSWORD to create the site}"
  : "${ADMIN_PASSWORD:?set ADMIN_PASSWORD to create the site}"
  bench new-site "$SITE_NAME" --mariadb-user-host-login-scope='%' \
    --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" \
    --admin-password "$ADMIN_PASSWORD" --install-app erpnext --install-app agent_tools
  bench --site "$SITE_NAME" enable-scheduler
  cp /home/frappe/image-version "$stamp"
elif ! cmp -s /home/frappe/image-version "$stamp"; then
  echo "New image ($(cat /home/frappe/image-version)); migrating $SITE_NAME"
  bench --site "$SITE_NAME" migrate
  cp /home/frappe/image-version "$stamp"
fi
# Only the first boot needs these; keep them out of gunicorn's and the worker's environment.
unset DB_ROOT_PASSWORD ADMIN_PASSWORD

# Frappe writes the encryption key into site_config.json the first time it needs one. Make sure
# it exists now, so every backup carries it before anything is encrypted with it.
bench --site "$SITE_NAME" execute frappe.utils.password.get_encryption_key >/dev/null

# The processes. Low memory: one gunicorn worker, recycled now and then; nginx with one
# worker process. When any one exits, stop the rest so Railway restarts the container.
pids=()
run() { "$@" & pids+=($!); }
run env/bin/gunicorn --chdir="$SITES" --bind=127.0.0.1:8000 \
  --workers="${GUNICORN_WORKERS:-1}" --threads="${GUNICORN_THREADS:-2}" --worker-class=gthread \
  --worker-tmp-dir=/dev/shm --timeout=120 \
  --max-requests="${GUNICORN_MAX_REQUESTS:-2000}" --max-requests-jitter=200 frappe.app:application
run env BACKEND=127.0.0.1:8000 SOCKETIO=127.0.0.1:9000 NGINX_LISTEN_PORT="$LISTEN_PORT" \
  FRAPPE_SITE_NAME_HEADER="$SITE_NAME" TRUST_UPSTREAM_FORWARDED_PROTO=on nginx-entrypoint.sh
run bash -c "cd '$SITES' && exec ../env/bin/python -m frappe.utils.bench_helper frappe worker --queue long,default,short"

trap 'kill -TERM "${pids[@]}" 2>/dev/null' TERM INT
status=0
wait -n "${pids[@]}" || status=$?
echo "a process exited (status $status); stopping the others" >&2
kill -TERM "${pids[@]}" 2>/dev/null || true
wait "${pids[@]}" || true
exit "$status"
