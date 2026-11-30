from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest

from grudgekeep.core.client import Client
from grudgekeep.core.daemon import Daemon, MedverifyBuild, locate_medverify
from grudgekeep.core.receipts import ReceiptStore, ReceiptVerifier

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def build() -> MedverifyBuild:
    root = locate_medverify(ROOT)
    if root is None:
        pytest.skip("medverify-fhir checkout not found; set GRUDGEKEEP_MEDVERIFY_DIR")
    found = MedverifyBuild(root)
    if missing := found.missing("2026q3"):
        pytest.skip("medverify-fhir is not built: " + ", ".join(str(p) for p in missing))
    return found


@pytest.fixture(scope="session")
def work_root():
    path = ROOT / ".grudgekeep" / "test-runs" / uuid.uuid4().hex[:12]
    path.mkdir(parents=True)
    path.chmod(0o700)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _daemon(build, work_root, quarter):
    with Daemon(build, work_root / quarter, quarter=quarter) as daemon:
        yield daemon


@pytest.fixture(scope="session")
def daemon_q3(build, work_root):
    yield from _daemon(build, work_root, "2026q3")


@pytest.fixture(scope="session")
def client_q3(daemon_q3):
    return Client(daemon_q3.base_url, daemon_q3.token)


@pytest.fixture(scope="session")
def verifier_q3(build, daemon_q3):
    return ReceiptVerifier(build.cli, daemon_q3.public_key_path)


@pytest.fixture(scope="session")
def store_q3(daemon_q3, verifier_q3):
    return ReceiptStore(daemon_q3.audit_dir, verifier_q3)
