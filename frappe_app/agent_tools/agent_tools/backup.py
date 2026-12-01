"""Daily off-site backup: Frappe's own backup (database, public and private files, and the site
config with its encryption key), encrypted to the owner's age public key, then uploaded to an
S3-compatible bucket such as Cloudflare R2.

Off unless the worker's environment sets all of:
  BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY
and optionally BACKUP_S3_PREFIX (default: the site name). Each run writes
`<prefix>/<UTC timestamp>/<file>.age`. Deleting old backups is left to the bucket's lifecycle rule,
so the key needs only to write objects.

Every file is encrypted with age to BACKUP_AGE_RECIPIENT (encrypt.py) before it's uploaded: the site
config inside holds the key to every stored secret. Without a valid recipient, or without the `age`
binary, nothing is uploaded and the run fails.

The backup is built in a temporary folder outside the sites volume and removed after the upload.
A failure lands in Error Log, titled "Off-site backup failed".
"""

import os
import shutil
import tempfile
from datetime import datetime, timezone

import frappe

ENV = ("BACKUP_S3_ENDPOINT", "BACKUP_S3_BUCKET", "BACKUP_S3_ACCESS_KEY_ID", "BACKUP_S3_SECRET_ACCESS_KEY")
LAST = "agent_tools:last_backup"


def configured() -> bool:
	return all(os.environ.get(k) for k in ENV)


def daily():
	"""The scheduled job (daily_long). With the bucket set but no age recipient, it fails (Error Log)
	rather than skip quietly or upload the secrets in the clear."""
	if configured():
		run()


def run() -> dict:
	from frappe.utils.backups import new_backup

	from agent_tools import encrypt

	stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
	prefix = (os.environ.get("BACKUP_S3_PREFIX") or frappe.local.site).strip("/")
	folder = tempfile.mkdtemp(prefix="agent_tools_backup_")
	try:
		keys = encrypt.recipients(os.environ.get(encrypt.ENV))  # before anything is written
		odb = new_backup(backup_path=folder, compress=True, force=True)
		paths = [odb.backup_path_db, odb.backup_path_conf, odb.backup_path_files, odb.backup_path_private_files]
		sealed = [encrypt.encrypt(p, keys) for p in paths if p and os.path.exists(p)]
		client = _client()
		uploaded = []
		for path in sealed:
			if os.path.exists(path):
				key = f"{prefix}/{stamp}/{os.path.basename(path)}"
				client.upload_file(path, os.environ["BACKUP_S3_BUCKET"], key)
				uploaded.append({"key": key, "bytes": os.path.getsize(path)})
		if len(uploaded) != len(paths):
			raise RuntimeError(f"backup produced {len(uploaded)} of {len(paths)} files")
		result = {"stamp": stamp, "files": uploaded}
		frappe.cache.set_value(LAST, result)
		return result
	except Exception:
		frappe.log_error(title="Off-site backup failed")
		raise
	finally:
		shutil.rmtree(folder, ignore_errors=True)


def _client():
	import boto3
	from botocore.config import Config

	return boto3.client(
		"s3",
		endpoint_url=os.environ["BACKUP_S3_ENDPOINT"],
		aws_access_key_id=os.environ["BACKUP_S3_ACCESS_KEY_ID"],
		aws_secret_access_key=os.environ["BACKUP_S3_SECRET_ACCESS_KEY"],
		region_name=os.environ.get("BACKUP_S3_REGION", "auto"),
		config=Config(retries={"max_attempts": 5, "mode": "standard"}),
	)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def run_now() -> dict:
	"""Queue a backup now, with the tick's token. For testing and before risky changes."""
	from agent_tools.tick import check_token

	check_token()
	if not configured():
		frappe.throw("Off-site backup isn't configured")
	from agent_tools import encrypt

	try:
		encrypt.recipients(os.environ.get(encrypt.ENV))
	except ValueError as e:
		frappe.throw(str(e))
	user = frappe.session.user
	frappe.set_user("Administrator")  # the job runs as whoever queued it
	try:
		frappe.enqueue("agent_tools.backup.run", queue="long", timeout=3600, deduplicate=True,
					   job_id="agent_tools_backup")
	finally:
		frappe.set_user(user)
	return {"queued": True, "last": frappe.cache.get_value(LAST)}
