"""The off-site backup's encryption (frappe_app/agent_tools/agent_tools/encrypt.py), no bench needed.

The round trip runs only where the `age` binary is installed (the production image has it)."""

import os
import shutil
import stat
import subprocess
import sys

import pytest

from agent_tools import encrypt

KEY = "age1ql3z7hjy54pw3hyww5ayyfg7zqgvc7w3j2elw8zmrj2kg5sfn9aqmcac8p"  # age's documented example key


@pytest.mark.parametrize("value", [None, "", " ,\n "])
def test_no_recipient_means_no_upload(value):
	with pytest.raises(ValueError, match="not uploaded unencrypted"):
		encrypt.recipients(value)


@pytest.mark.parametrize("value", ["hunter2", "AGE1ABC", f"{KEY},not-a-key", "ssh-dss AAAA"])
def test_something_that_isnt_a_public_key_is_refused(value):
	with pytest.raises(ValueError, match="isn't an age or SSH public key"):
		encrypt.recipients(value)


def test_one_or_more_public_keys():
	ssh = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl owner@laptop"
	assert encrypt.recipients(f" {KEY} ") == [KEY]
	assert encrypt.recipients(f"{KEY},\n{ssh}\n") == [KEY, ssh]


def test_every_recipient_is_passed_to_age():
	assert encrypt.command("/b/db.sql.gz", "/b/db.sql.gz.age", ["k1", "k2"], "/usr/bin/age") == [
		"/usr/bin/age", "--encrypt", "--recipient", "k1", "--recipient", "k2", "--output", "/b/db.sql.gz.age", "/b/db.sql.gz"]


def fake_age(tmp_path, code: int) -> str:
	"""A stand-in for the age binary: writes a marked copy of its input, or fails."""
	path = tmp_path / "age"
	path.write_text(f"""#!{sys.executable}
import sys
a = sys.argv
if {code}:
    sys.stderr.write("age: error: boom")
    sys.exit({code})
open(a[a.index("--output") + 1], "w").write("SEALED:" + open(a[-1]).read())
""")
	path.chmod(path.stat().st_mode | stat.S_IEXEC)
	return str(path)


def test_the_plain_file_is_replaced_by_the_encrypted_one(tmp_path):
	plain = tmp_path / "site_config_backup.json"
	plain.write_text('{"encryption_key": "secret"}')
	out = encrypt.encrypt(str(plain), [KEY], age=fake_age(tmp_path, 0))
	assert out == str(plain) + ".age" and not plain.exists()
	assert open(out).read().startswith("SEALED:")


def test_a_failed_encryption_uploads_nothing_and_keeps_no_partial_file(tmp_path):
	plain = tmp_path / "db.sql.gz"
	plain.write_text("rows")
	with pytest.raises(RuntimeError, match="boom"):
		encrypt.encrypt(str(plain), [KEY], age=fake_age(tmp_path, 1))
	assert not os.path.exists(str(plain) + ".age")


def test_without_age_installed_nothing_is_encrypted(tmp_path, monkeypatch):
	monkeypatch.setattr(shutil, "which", lambda name: None)
	plain = tmp_path / "db.sql.gz"
	plain.write_text("rows")
	with pytest.raises(RuntimeError, match="age isn't installed"):
		encrypt.encrypt(str(plain), [KEY])
	assert plain.exists()


@pytest.mark.skipif(not (shutil.which("age") and shutil.which("age-keygen")), reason="age isn't installed here")
def test_only_the_private_key_decrypts_it(tmp_path):
	key = tmp_path / "key.txt"
	subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
	public = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout.strip()
	plain = tmp_path / "site_config_backup.json"
	plain.write_text('{"encryption_key": "secret", "db_password": "secret"}')
	out = encrypt.encrypt(str(plain), encrypt.recipients(public))
	assert b"secret" not in open(out, "rb").read()
	back = subprocess.run(["age", "-d", "-i", str(key), out], check=True, capture_output=True, text=True).stdout
	assert back == '{"encryption_key": "secret", "db_password": "secret"}'
