import json

import pytest

from grudgekeep.agents import buggy_agent
from grudgekeep.core.types import (
    API,
    CheckRequest,
    CheckResult,
    Diagnostic,
    NcciLine,
    Receipt,
    line_digest,
)

NCCI_LINE_VECTOR = (
    '{"units": 2, "beneficiary": "synthetic-beneficiary-é", '
    '"billing_provider": "synthetic-provider", '
    '"date": "2026-11-02", "setting": "practitioner", "code": "Y9061", "modifiers": ["XU"], '
    '"modifier_evidence": [{"related_line": 1, "modifier": "XU", "basis": "separate_structure"}], '
    '"abn_liability_shift_attempted": false}'
)
NCCI_LINE_VECTOR_SHA256 = "5fa9a0299780a84db39898829fb5579e59073dc36fe88e65e85415e59d00f854"


def test_line_digest_matches_the_pinned_medverify_vector():
    assert line_digest(json.loads(NCCI_LINE_VECTOR)) == NCCI_LINE_VECTOR_SHA256


def test_line_digest_ignores_key_order():
    line = NcciLine(code="Y9001", date="2026-08-12").to_dict()
    assert line_digest(dict(reversed(list(line.items())))) == line_digest(line)


def test_line_digest_changes_with_any_field():
    a = NcciLine(code="Y9001", date="2026-08-12")
    assert a.digest() != NcciLine(code="Y9001", date="2026-08-12", units=2).digest()


def test_request_refuses_candidate_domain_missing_from_checks():
    with pytest.raises(ValueError, match="not in checks"):
        CheckRequest(
            run="r",
            attempt="a",
            checks=("ncci",),
            candidate={"ncci": {"claims": []}, "pas": {"request": "{}"}},
            bindings={},
        )


def test_request_refuses_checks_without_a_candidate():
    with pytest.raises(ValueError, match="without a candidate"):
        CheckRequest(
            run="r", attempt="a", checks=("ncci", "pas"), candidate={"ncci": {}}, bindings={}
        )


def test_ncci_request_binds_every_line_in_order():
    body = CheckRequest.ncci("run-1", "attempt-1", buggy_agent()).to_body()
    assert body["api"] == API
    assert body["checks"] == list(body["candidate"]) == ["ncci"]
    bound = body["bindings"]["ncci_claims"][0]
    assert bound["claim"] == "buggy"
    assert bound["lines"] == [
        line_digest(line) for line in body["candidate"]["ncci"]["claims"][0]["lines"]
    ]


def test_changing_a_body_does_not_change_the_request():
    request = CheckRequest.ncci("run-1", "attempt-1", buggy_agent())
    body = request.to_body()
    body["bindings"]["ncci_claims"][0]["lines"].clear()
    assert request.to_body()["bindings"]["ncci_claims"][0]["lines"]


def test_check_result_reads_a_daemon_response():
    result = CheckResult.from_response(
        {
            "api": API,
            "agent_view": {
                "verdict": "fail",
                "diagnostics": [
                    {"code": "ptp_modifier_prohibited", "locator": "entry:2"},
                    {"code": "mue_exceeded", "locator": "entry:1"},
                ],
            },
            "level": "L2",
            "receipt_sha256": "ab" * 32,
        }
    )
    assert result.diagnostics[0] == Diagnostic("ptp_modifier_prohibited", "entry:2")
    assert result.finding_codes == ("mue_exceeded", "ptp_modifier_prohibited")


def test_receipt_payload_missing_a_field_is_refused():
    with pytest.raises(KeyError):
        Receipt.from_payload({"schema_version": 2})
