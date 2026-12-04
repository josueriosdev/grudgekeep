from __future__ import annotations

import secrets
import shutil
import uuid
from pathlib import Path

import pytest
from jaeger_runner import VERSION, find_binary, run_jaeger, verified

from grudgekeep.core.client import Client
from grudgekeep.core.daemon import Daemon, MedverifyBuild, locate_medverify
from grudgekeep.core.receipts import ReceiptStore, ReceiptVerifier
from grudgekeep.telemetry.exporter import make_tracer, traced_check

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def build() -> MedverifyBuild:
    root = locate_medverify(ROOT)
    if root is None:
        pytest.skip("medverify-fhir checkout not found; set GRUDGEKEEP_MEDVERIFY_DIR")
    found = MedverifyBuild(root)
    if missing := found.missing("2026q3", "2026q4"):
        pytest.skip("medverify-fhir is not built: " + ", ".join(str(p) for p in missing))
    return found


@pytest.fixture(scope="session")
def work_root():
    path = ROOT / ".grudgekeep" / "test-runs" / uuid.uuid4().hex[:12]
    path.mkdir(parents=True)
    path.chmod(0o700)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="session")
def spans_path(work_root):
    return work_root / "spans.jsonl"


@pytest.fixture(scope="session")
def tracer(spans_path):
    tracer, provider = make_tracer(spans_path)
    yield tracer
    provider.shutdown()


@pytest.fixture
def key() -> bytes:
    return secrets.token_bytes(32)


def _daemon(build, work_root, quarter):
    with Daemon(build, work_root / quarter, quarter=quarter) as daemon:
        yield daemon


@pytest.fixture(scope="session")
def daemon_q3(build, work_root):
    yield from _daemon(build, work_root, "2026q3")


@pytest.fixture(scope="session")
def daemon_q4(build, work_root):
    yield from _daemon(build, work_root, "2026q4")


@pytest.fixture(scope="session")
def client_q3(daemon_q3):
    return Client(daemon_q3.base_url, daemon_q3.token)


@pytest.fixture(scope="session")
def verifier_q3(build, daemon_q3):
    return ReceiptVerifier(build.cli, daemon_q3.public_key_path)


@pytest.fixture(scope="session")
def store_q3(daemon_q3, verifier_q3):
    return ReceiptStore(daemon_q3.audit_dir, verifier_q3)


@pytest.fixture(scope="session")
def check_q3(client_q3, store_q3, tracer):
    return lambda request: traced_check(tracer, client_q3, request, store_q3.load)


@pytest.fixture(scope="session")
def check_q4(build, daemon_q4, tracer):
    client = Client(daemon_q4.base_url, daemon_q4.token)
    store = ReceiptStore(daemon_q4.audit_dir, ReceiptVerifier(build.cli, daemon_q4.public_key_path))
    return lambda request: traced_check(tracer, client, request, store.load)


@pytest.fixture(scope="session")
def jaeger_binary():
    binary = find_binary(ROOT)
    if binary is None:
        pytest.skip("jaeger binary not found; set GRUDGEKEEP_JAEGER_DIR to its folder")
    if not verified(binary):
        pytest.skip(f"{binary} does not match a pinned jaeger {VERSION} hash; not running it")
    return binary


@pytest.fixture(scope="session")
def jaeger(jaeger_binary, work_root):
    with run_jaeger(jaeger_binary, work_root / "jaeger") as urls:
        yield urls
