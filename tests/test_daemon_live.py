import hashlib
import shutil

import pytest

from grudgekeep.agents import PTP_PAIR, buggy_agent, fixed_agent
from grudgekeep.core.client import Client, ClientError
from grudgekeep.core.daemon import Daemon, DaemonError
from grudgekeep.core.receipts import ReceiptVerifier, parse_receipt
from grudgekeep.core.types import API, CheckRequest


def test_daemon_reports_api_and_level(client_q3):
    result = client_q3.check(CheckRequest.ncci("guard", "api", fixed_agent()))
    assert result.api == API
    assert result.level == "L2"


def test_buggy_agent_fails_on_the_ptp_pair_with_a_valid_binding(client_q3):
    result = client_q3.check(CheckRequest.ncci("loop", "buggy", buggy_agent()))
    assert result.verdict == "fail"
    assert [(d.code, d.locator) for d in result.diagnostics] == [
        ("ptp_modifier_prohibited", "entry:2")
    ]


def test_fixed_agent_passes(client_q3):
    result = client_q3.check(CheckRequest.ncci("loop", "fixed", fixed_agent()))
    assert result.verdict == "pass"
    assert result.diagnostics == ()


def test_daemon_refuses_a_wrong_binding(client_q3):
    body = CheckRequest.ncci("binding", "wrong", buggy_agent()).to_body()
    body["bindings"]["ncci_claims"][0]["lines"][1] = "0" * 64
    response = client_q3.post(body)
    assert response.status == 200
    assert response.body["agent_view"]["verdict"] == "fail"
    assert [d["code"] for d in response.body["agent_view"]["diagnostics"]] == ["input_invalid"]


def test_daemon_refuses_swapped_line_order(client_q3):
    body = CheckRequest.ncci("binding", "swapped", buggy_agent()).to_body()
    lines = body["bindings"]["ncci_claims"][0]["lines"]
    lines.reverse()
    response = client_q3.post(body)
    assert [d["code"] for d in response.body["agent_view"]["diagnostics"]] == ["input_invalid"]


def test_daemon_answers_400_to_a_malformed_binding(client_q3):
    body = CheckRequest.ncci("binding", "malformed", buggy_agent()).to_body()
    body["bindings"]["ncci_claims"][0]["lines"][0] = "zz"
    response = client_q3.post(body)
    assert response.status == 400
    assert response.body["error"] == "bad_request"


def test_daemon_refuses_a_wrong_token(daemon_q3):
    with pytest.raises(ClientError) as err:
        Client(daemon_q3.base_url, "0" * 48).check(CheckRequest.ncci("auth", "bad", fixed_agent()))
    assert err.value.status == 401


def test_receipt_file_matches_the_response_hash(client_q3, store_q3):
    result = client_q3.check(CheckRequest.ncci("receipt", "hash", buggy_agent()))
    data = store_q3.path(result.receipt_sha256).read_bytes()
    assert hashlib.sha256(data).hexdigest() == result.receipt_sha256


def test_receipt_fields_match_the_check(client_q3, store_q3):
    result = client_q3.check(CheckRequest.ncci("receipt", "fields", buggy_agent()))
    receipt = parse_receipt(store_q3.path(result.receipt_sha256).read_bytes())
    assert receipt.schema_version == 2
    assert (receipt.run, receipt.attempt) == ("receipt", "fields")
    assert receipt.quarter == "2026q3"
    assert receipt.checks == ("ncci",)
    assert receipt.evaluated == {"ncci": len(PTP_PAIR)}
    assert receipt.outcome == result.verdict
    assert receipt.finding_codes == tuple(sorted({d.code for d in result.diagnostics}))
    assert receipt.engine_build.startswith("medverify-daemon ")


@pytest.mark.parametrize("agent", [buggy_agent, fixed_agent])
def test_receipt_verifies(client_q3, store_q3, verifier_q3, agent):
    result = client_q3.check(CheckRequest.ncci("receipt", agent.__name__, agent()))
    assert verifier_q3.verify(store_q3.path(result.receipt_sha256))


@pytest.mark.parametrize("where", ["payload", "signature"])
def test_flipped_receipt_byte_fails(client_q3, store_q3, verifier_q3, tmp_path, where):
    result = client_q3.check(CheckRequest.ncci("receipt", f"flip-{where}", buggy_agent()))
    copy = tmp_path / "receipt.cose"
    shutil.copy(store_q3.path(result.receipt_sha256), copy)
    data = bytearray(copy.read_bytes())
    index = data.index(b'"quarter"') + 2 if where == "payload" else len(data) - 1
    data[index] ^= 0x01
    copy.write_bytes(bytes(data))
    assert not verifier_q3.verify(copy)


def test_receipt_from_another_daemon_key_fails(build, client_q3, store_q3, work_root):
    result = client_q3.check(CheckRequest.ncci("receipt", "other-key", fixed_agent()))
    with Daemon(build, work_root / "other-key") as other:
        verifier = ReceiptVerifier(build.cli, other.public_key_path)
        assert not verifier.verify(store_q3.path(result.receipt_sha256))


def test_daemon_stops_cleanly(build, work_root):
    daemon = Daemon(build, work_root / "stop").start()
    daemon.stop()
    assert daemon.port is None
    with pytest.raises(DaemonError, match="not running"):
        _ = daemon.base_url
