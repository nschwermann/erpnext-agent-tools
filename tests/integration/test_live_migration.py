"""End to end against the local ERPNext stack (docker/compose.yml). Opt in with:

    uv run pytest -m integration

Each test resets the demo site, so don't run these against a site you care about.
"""

import os
import subprocess
from pathlib import Path

import pytest

import mini_company
from eat.erp.client import ERPClient, ERPError
from eat.migrate import plan as planmod
from eat.migrate.apply import Applier
from eat.migrate.snapshot import Snapshot
from eat.migrate.verify import Verifier

pytestmark = pytest.mark.integration
REPO = Path(__file__).resolve().parents[2]


def reset_site():
    subprocess.run([str(REPO / "docker" / "reset-site.sh")], check=True, capture_output=True)


@pytest.fixture
def erp():
    os.environ.setdefault("EAT_ERP_USER", "Administrator")
    os.environ.setdefault("EAT_ERP_PASSWORD", "admin")
    try:
        ERPClient()
    except ERPError as e:
        pytest.skip(f"local ERPNext not reachable: {e}")
    reset_site()
    return ERPClient()


def test_synthetic_company_applies_cleanly(erp, data_dir):
    snap = Snapshot(mini_company.write(data_dir))
    run, _ = planmod.write(planmod.build(snap), snap)
    stats = Applier(erp, run, log=print).apply()
    assert stats["failed"] == 0
    # Every Journal Entry and invoice was submitted, and the closing finished.
    assert not erp.get_list("Journal Entry", filters={"docstatus": 0})
    pcv = erp.get_list("Period Closing Voucher", fields=["gle_processing_status"])
    assert [p["gle_processing_status"] for p in pcv] == ["Completed"]
    # Applying again creates nothing.
    assert Applier(erp, run, log=print).apply()["done"] == 0


def test_sandbox_snapshot_verifies_to_the_cent(erp):
    try:
        snap = Snapshot.latest()
    except FileNotFoundError:
        pytest.skip("no QBO sandbox snapshot; run `eat migrate extract` first")
    if not snap.manifest.get("sandbox"):
        pytest.skip("latest snapshot is not a sandbox company")
    run, _ = planmod.write(planmod.build(snap), snap)
    planmod.journal_path(run, erp.url).unlink(missing_ok=True)
    assert Applier(erp, run, log=print).apply()["failed"] == 0
    ok, report = Verifier(erp, snap, run).verify()
    assert ok, report.read_text()
