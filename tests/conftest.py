import pytest

import mini_company
from eat.migrate import plan as planmod
from eat.migrate.snapshot import Snapshot


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("EAT_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def snap(data_dir):
    return Snapshot(mini_company.write(data_dir))


@pytest.fixture
def plan(snap):
    return planmod.build(snap)


@pytest.fixture
def ops(plan):
    return {op.key: op for op in plan.ops}


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs the local ERPNext stack and a QBO sandbox snapshot")
