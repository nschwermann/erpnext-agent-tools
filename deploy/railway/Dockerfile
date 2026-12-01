# ERPNext v16 with agent_tools, as one container that can sleep when idle (Railway App Sleeping).
# nginx, gunicorn, one RQ worker and two small local Redis instances, started by start.sh. There is no
# `bench schedule` and no socketio: both keep a sleeping host awake (see agent_tools/tick.py).
# MariaDB is a separate service. Build context: the repo root. `age` encrypts the off-site backup
# (agent_tools/backup.py) to the owner's public key.
FROM frappe/erpnext:v16.60.0

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends redis-server age \
 && rm -rf /var/lib/apt/lists/* \
 && sed -i 's/^worker_processes .*/worker_processes 1;/' /etc/nginx/nginx.conf \
 && sed -i 's/^\(\s*\)listen \${NGINX_LISTEN_PORT};/&\n\1listen [::]:${NGINX_LISTEN_PORT};/' /templates/nginx/frappe.conf.template

USER frappe
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:root frappe_app/agent_tools apps/agent_tools
RUN env/bin/pip install --no-cache-dir -e apps/agent_tools \
 && ln -s /home/frappe/frappe-bench/apps/agent_tools/agent_tools/public assets/agent_tools \
 && printf 'frappe\nerpnext\nagent_tools\n' > sites/apps.txt \
 && mkdir -p /home/frappe/sites-template \
 && cp sites/apps.txt sites/apps.json /home/frappe/sites-template/ \
 && (cat apps/frappe/frappe/__init__.py apps/erpnext/erpnext/__init__.py | grep __version__; \
     find apps/agent_tools -type f -not -path '*/__pycache__/*' -not -path '*.egg-info*' | sort | xargs sha256sum) \
    | sha256sum | cut -c1-16 > /home/frappe/image-version

COPY --chown=frappe:root deploy/railway/start.sh /home/frappe/

# start.sh runs as root (Railway mounts volumes owned by root), fixes ownership of the
# sites volume, then runs everything as frappe.
USER root
# Fewer malloc arenas: threaded Python otherwise holds memory it has freed.
ENV PORT=8080 MALLOC_ARENA_MAX=2
EXPOSE 8080
CMD ["/home/frappe/start.sh"]
