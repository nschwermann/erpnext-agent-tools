"""Encrypt the off-site backup to the owner's public key before it leaves the server (backup.py).
Pure, no frappe: tested in tests/test_backup_encrypt.py.

Frappe's backup holds the database and the site config, and the site config holds the key that
decrypts every stored password (Plaid tokens, API secrets) and the database password. Uploaded as
is, anyone who can read the bucket can read all of it. So each file is encrypted with age
(https://age-encryption.org) to the public key(s) in BACKUP_AGE_RECIPIENT. The private key stays
offline with the owner: the server can write backups and can't read them back.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

ENV = "BACKUP_AGE_RECIPIENT"
# An age public key (age1..., including plugin keys such as age1yubikey1...) or an SSH public key.
_KEY = re.compile(r"^(age1[0-9a-z]+|ssh-ed25519 \S+( .*)?|ssh-rsa \S+( .*)?)$")


def recipients(value: str | None) -> list[str]:
	"""The public keys in BACKUP_AGE_RECIPIENT: one or more, separated by commas or new lines.
	Raises ValueError when there are none or one isn't a public key, so a backup is never uploaded
	unencrypted."""
	keys = [k.strip() for k in re.split(r"[,\n]", value or "") if k.strip()]
	if not keys:
		raise ValueError(f"{ENV} isn't set: the backup is not uploaded unencrypted. Set it to the owner's age public key.")
	bad = [k for k in keys if not _KEY.match(k)]
	if bad:
		raise ValueError(f"{ENV} holds something that isn't an age or SSH public key (starts {bad[0][:12]!r})")
	return keys


def command(path: str, out: str, keys: list[str], age: str = "age") -> list[str]:
	cmd = [age, "--encrypt"]
	for k in keys:
		cmd += ["--recipient", k]
	return [*cmd, "--output", out, path]


def encrypt(path: str, keys: list[str], age: str | None = None) -> str:
	"""Encrypt `path` to `path`.age, delete the plain file, and return the new path."""
	age = age or shutil.which("age")
	if not age:
		raise RuntimeError("age isn't installed: the backup is not uploaded unencrypted")
	out = path + ".age"
	done = subprocess.run(command(path, out, keys, age), capture_output=True, text=True, timeout=3600)
	if done.returncode != 0 or not os.path.exists(out):
		if os.path.exists(out):
			os.remove(out)
		raise RuntimeError(f"age failed on {os.path.basename(path)}: {(done.stderr or '').strip()[:300]}")
	os.remove(path)
	return out
