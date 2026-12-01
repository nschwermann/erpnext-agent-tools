# Deploying to Railway, sleeping when idle

ERPNext normally runs as eight containers, and several of them talk on timers: the scheduler
checks the database every 4 minutes, the worker heartbeats, Redis sends keepalives and socketio
holds a connection open. Railway's App Sleeping stops a service only after a few minutes with no
outbound traffic, so that stack never sleeps. This layout does, and it's sized for low memory.

| Service | What | Sleeps |
|---|---|---|
| `erp` | This repo, built from `deploy/railway/Dockerfile`: nginx, gunicorn (1 worker), one RQ worker and two small local Redis instances, started by `start.sh`. Volume at `/home/frappe/frappe-bench/sites`. | Yes |
| `mariadb` | Image `mariadb:11.8`, volume at `/var/lib/mysql`. | No (see below) |
| `tick` | A cron service (image `curlimages/curl`, schedule `0 */6 * * *`) that wakes `erp` and runs due jobs. | Exits after each run |

**What's left out, and what replaces it:**
- **No `bench schedule`.** Scheduled jobs are queued by `agent_tools.tick` instead (see that
  module): every 6 hours by the `tick` cron, and while someone is signed in, at most every 4
  minutes. Each job records when it last ran, so one that came due during sleep runs at the
  next tick.
- **No socketio.** Pages don't update live; reload to see changes. The browser client stops
  retrying after 3 attempts, so an open tab doesn't keep the app awake.
- **No Flow server.** Frappe's Flow assistant runs a ~270 MB server that starts itself on install
  and migrate. `start.sh` sets `flow_server_manager: supervisor`, so Frappe leaves starting it to
  a supervisor that doesn't exist, and `agent_tools/slim.py` closes Flow's doctypes to everyone
  but Administrator.
- **No honcho.** `start.sh` starts the three processes itself and stops the container when any
  of them exits. Honcho's Python helpers cost about 115 MB.
- **Redis is local and in memory.** The cache instance is capped (`REDIS_CACHE_MAXMEMORY`,
  default 48 MB) and evicts least-recently-used keys; the queue instance never evicts. Both start
  empty on each wake. Jobs still queued when the container stops are lost; scheduled ones are
  queued again at the next tick.
- **What waits for the next wake while the app sleeps:** outgoing email, reminders, the bank-queue
  sweep. Bank imports queue their own sweep.

**Slimmed to bookkeeping** (`agent_tools_slim: 1`, see `agent_tools/slim.py`): a Module Profile
hides the modules a bookkeeping site never opens (Stock, Selling, Buying, CRM, Manufacturing,
Projects, Website, Flow and others) from navigation, and the scheduled jobs for them are stopped.
Documents in a hidden module, such as Customers and Items, still open from links and search.

## Memory
Measured locally after signing in and opening the desk: gunicorn ~145 MB (master and one
worker), the RQ worker ~55 MB, the two Redis instances ~30 MB, nginx ~12 MB. Knobs, all optional
variables on `erp`: `GUNICORN_WORKERS` (1), `GUNICORN_THREADS` (2), `GUNICORN_MAX_REQUESTS` (2000;
the worker restarts after this many requests, which returns memory Python has kept),
`REDIS_CACHE_MAXMEMORY` (48mb). `MALLOC_ARENA_MAX=2` is set in the image. nginx runs one worker
process.

MariaDB is held to about 250 MB by its start command: a 128 MB buffer pool, small MyISAM/Aria
caches, 30 connections and no performance schema.

## Service settings
Railway reads `railway.toml` / `railway.json` only until 2026-12-01, so these live in the service
settings instead.

`erp`:
- Builder Dockerfile, path `deploy/railway/Dockerfile`; healthcheck `/api/method/ping`, timeout
  900 s (the first boot creates the site); restart on failure, 5 retries; App Sleeping on.
- Variables:
  - `SITE_NAME`: the site's host name.
  - `DB_HOST=mariadb.railway.internal`, `DB_PORT=3306`.
  - `DB_ROOT_PASSWORD`: the same value as `mariadb`'s `MARIADB_ROOT_PASSWORD`. Used only on the
    first boot, to create the site's database.
  - `ADMIN_PASSWORD`: used only on the first boot.
  - Once the site exists, remove `DB_ROOT_PASSWORD` and `ADMIN_PASSWORD` from `erp`: `start.sh` reads
    them only to create the site, and unsets them before starting the processes. Set them again only
    to create the site on an empty volume.
  - `TICK_TOKEN`: a random string, shared with `tick`.
  - `PORT=8080`.
  - Off-site backup (optional, `agent_tools/backup.py`): `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`,
    `BACKUP_S3_ACCESS_KEY_ID`, `BACKUP_S3_SECRET_ACCESS_KEY`, `BACKUP_S3_PREFIX` (default: the
    site name), and `BACKUP_AGE_RECIPIENT` (required with the others: the owner's age public key,
    see [Backups](#backups)).
  - Bank feeds (optional, `agent_tools/plaid.py`): `PLAID_CLIENT_ID`, `PLAID_SECRET`, `PLAID_ENV`
    (`production` or `sandbox`), and `PLAID_CLIENT_NAME` (the name Plaid Link shows). Set the secret
    with `railway variable set PLAID_SECRET --stdin`, so it never appears on a command line.

`mariadb`:
- `MARIADB_ROOT_PASSWORD`. App Sleeping **off**: with both sleeping, MariaDB falls asleep on its own
  while `erp` is still awake, and the next requests fail with "Can't connect to server" until it's up.
  Nothing is half-written (each request is one transaction), but one-off background jobs (a sweep
  after an import, a backup run by hand) fail silently. Awake, it costs about 200 MB.
- Start command:
  `docker-entrypoint.sh mariadbd --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci --skip-character-set-client-handshake --innodb-snapshot-isolation=OFF --innodb-buffer-pool-size=128M --key-buffer-size=8M --aria-pagecache-buffer-size=16M --max-connections=30 --table-open-cache=400 --table-definition-cache=400 --tmp-table-size=16M --max-heap-table-size=16M --innodb-log-buffer-size=8M --thread-cache-size=4 --performance-schema=OFF --skip-name-resolve`

`tick`:
- `TICK_TOKEN`. Cron schedule `0 */6 * * *`.
- Start command:
  `curl -fsS --retry 6 --retry-delay 20 --retry-all-errors -X POST -H "X-Tick-Token: $TICK_TOKEN" http://erp.railway.internal:8080/api/method/agent_tools.tick.run`

Keep secrets in Railway variables (or 1Password), never in this repo. No public TCP proxy on MariaDB.
`.railwayignore` limits `railway up` to what the Dockerfile copies. The image adds an IPv6 `listen`
to Frappe's nginx template, so `tick` can reach `erp.railway.internal` on either address family.

## Boot
`start.sh`:
- fixes the volume's ownership;
- writes `common_site_config.json` from the variables;
- waits for MariaDB (which may be waking);
- creates the site on the first boot, otherwise runs `bench migrate` when the image changed (`.image-version` in the site folder);
- starts the processes.

`bench migrate` isn't a pre-deploy command because Railway runs those without the volume.

**The volume holds the site's `site_config.json`, which has the encryption key.** Without it,
stored passwords and API secrets in a restored database can't be read. `start.sh` creates the key
at boot, so every backup carries it (encrypted, see [Backups](#backups)).

## Backups
With `BACKUP_S3_*` set, a daily job (run at the first tick after midnight) takes Frappe's backup
(the database, public and private files, and the site config with the encryption key), encrypts
each file with [age](https://age-encryption.org) to `BACKUP_AGE_RECIPIENT`, and uploads the `.age`
files to `<prefix>/<UTC timestamp>/` in the bucket. Give it a key that can only write that bucket,
and let a bucket lifecycle rule delete old backups; the job never deletes. A failure lands in Error
Log as "Off-site backup failed".

**Why encrypted.** The site config holds `encryption_key`, which decrypts every stored password
(Plaid access tokens, API secrets), and `db_password`. Anyone who could read a plain backup could
read all of it. The server holds only the public key, so it can write backups and can't read them.
Without `BACKUP_AGE_RECIPIENT` (or with a value that isn't a public key) nothing is uploaded: the job
fails and logs the error, and `run_now` refuses.

The key pair, made once on the owner's own machine (not the server):
```
age-keygen -o backup-key.txt      # prints "Public key: age1..."
```
Set `BACKUP_AGE_RECIPIENT` on `erp` to that `age1...` public key (several, comma separated, encrypt
to each; an `ssh-ed25519` public key works too). Keep `backup-key.txt` offline, in 1Password say:
it's the only way to read a backup, and it must never be a Railway variable.

Take one now (before an upgrade, say) with the tick token:
`curl -X POST -H "X-Tick-Token: $TICK_TOKEN" https://<site>/api/method/agent_tools.backup.run_now`

Restore: download a timestamp folder, decrypt every file with the private key,
```
for f in *.age; do age -d -i backup-key.txt -o "${f%.age}" "$f"; done
```
then on a bench `bench --site <site> restore <database.sql.gz> --with-public-files <files.tgz>
--with-private-files <private-files.tgz>`, and copy `encryption_key` from `site_config_backup.json`
into the site's `site_config.json`. Delete the decrypted files when done.

## Before real data goes in
- 2FA for every person's account, and a personal System Manager user rather than Administrator
  (Administrator keeps every module and Flow).
- Without a Cloudflare zone there's no login wall in front of the site, so scanners can wake it.
  Watch the metrics; if they keep it awake, move the domain behind Cloudflare and put Access on
  `/app` and `/login`, with a bypass for `/api` and the Plaid webhook.
