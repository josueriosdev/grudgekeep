import copy
import hashlib
import json

import pytest
from support import real_claims

from grudgekeep.core.types import CheckRequest
from grudgekeep.replay.bundle import Expectation, promote
from grudgekeep.replay.importer import ImportRefused, build_bundle, load_incident
from grudgekeep.replay.runner import reproduce
from grudgekeep.telemetry.exporter import (
    CLAIMS_ATTR,
    CLAIMS_SHA_ATTR,
    make_tracer,
    read_spans,
    traced_check,
)
from grudgekeep.telemetry.source import TraceNotFound


class ListSource:
    def __init__(self, spans):
        self.spans = spans

    def get_trace(self, trace_id):
        found = [s for s in self.spans if s["trace_id"] == trace_id]
        if not found:
            raise TraceNotFound(trace_id)
        return copy.deepcopy(found)


@pytest.fixture
def span(client_q3, store_q3, tmp_path, key):
    path = tmp_path / "spans.jsonl"
    tracer, provider = make_tracer(path)
    traced_check(
        tracer, client_q3, CheckRequest.ncci("imp", "buggy", real_claims()), store_q3.load, key
    )
    provider.shutdown()
    [row] = read_spans(path)
    return row


def test_a_trace_becomes_an_unpromoted_bundle(span, check_q3):
    incident = load_incident(ListSource([span]), span["trace_id"])
    bundle = build_bundle(incident, check_q3, label="ptp_pair")
    assert not bundle.promoted
    assert bundle.observed == Expectation("fail", ("ptp_modifier_prohibited",))
    assert bundle.baseline.quarter == "2026q3"
    assert "REAL-BENE-777" not in str(bundle.to_dict())
    assert [c.to_dict() for c in bundle.recorded] == json.loads(span["attributes"][CLAIMS_ATTR])


def test_an_imported_bundle_replays_to_the_same_verdict(span, check_q3):
    bundle = promote(
        build_bundle(load_incident(ListSource([span]), span["trace_id"]), check_q3, "x")
    )
    run = reproduce(check_q3, bundle, run="imp-replay")
    assert run.target.matches(run.result)


def _refused(span, mutate, match):
    mutate(span)
    with pytest.raises(ImportRefused, match=match):
        load_incident(ListSource([span]), span["trace_id"])


def test_a_cut_claim_is_refused(span):
    _refused(
        span,
        lambda s: s["attributes"].update({CLAIMS_ATTR: s["attributes"][CLAIMS_ATTR][:-5]}),
        "hash",
    )


def test_an_edited_claim_is_refused(span):
    _refused(
        span,
        lambda s: s["attributes"].update(
            {CLAIMS_ATTR: s["attributes"][CLAIMS_ATTR].replace("Y9001", "Y9002")}
        ),
        "hash",
    )


def test_a_missing_hash_is_refused(span):
    _refused(span, lambda s: s["attributes"].pop(CLAIMS_SHA_ATTR), "missing")


def test_a_foreign_span_is_refused(span):
    _refused(
        span,
        lambda s: s.update({"name": "http.request", "attributes": {"http.method": "GET"}}),
        "no medverify.check span",
    )


def test_another_schema_is_refused(span):
    _refused(
        span,
        lambda s: s.update({"schema_url": "https://opentelemetry.io/schemas/1.0.0"}),
        "no medverify.check span",
    )


def test_two_check_spans_are_ambiguous(span):
    other = copy.deepcopy(span)
    other["span_id"] = "0" * 16
    with pytest.raises(ImportRefused, match="more than one"):
        load_incident(ListSource([span, other]), span["trace_id"])


def test_an_unknown_trace_is_refused(span):
    with pytest.raises(ImportRefused, match="not found"):
        load_incident(ListSource([span]), "e" * 32)


def test_the_wrong_quarter_is_refused(span, check_q4):
    incident = load_incident(ListSource([span]), span["trace_id"])
    with pytest.raises(ImportRefused, match="2026q3.*2026q4"):
        build_bundle(incident, check_q4, label="x")


def test_a_changed_verdict_is_refused(span, check_q3):
    span["attributes"]["medverify.verdict"] = "pass"
    span["attributes"]["medverify.finding_codes"] = []
    incident = load_incident(ListSource([span]), span["trace_id"])
    with pytest.raises(ImportRefused, match="verdict"):
        build_bundle(incident, check_q3, label="x")


def _with_claims(span, raw):
    span["attributes"][CLAIMS_ATTR] = raw
    span["attributes"][CLAIMS_SHA_ATTR] = hashlib.sha256(raw.encode()).hexdigest()


def test_a_claim_with_real_ids_is_refused_even_with_a_matching_hash(span):
    raw = json.dumps(
        [
            {
                "name": "REAL-CLAIM-999",
                "lines": [
                    {
                        "beneficiary": "REAL-BENE-777",
                        "billing_provider": "REAL-PROV-888",
                        "code": "Y9001",
                        "date": "2026-08-12",
                        "modifiers": [],
                        "setting": "practitioner",
                        "units": 1,
                    }
                ],
            }
        ]
    )
    _with_claims(span, raw)
    with pytest.raises(ImportRefused, match="not minimized"):
        load_incident(ListSource([span]), span["trace_id"])


def test_a_partly_minimized_claim_is_refused(span):
    claims = json.loads(span["attributes"][CLAIMS_ATTR])
    claims[0]["lines"][1]["beneficiary"] = "REAL-BENE-777"
    _with_claims(span, json.dumps(claims))
    with pytest.raises(ImportRefused, match="not minimized"):
        load_incident(ListSource([span]), span["trace_id"])


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        (CLAIMS_ATTR, 5),
        (CLAIMS_SHA_ATTR, ["x"]),
        ("medverify.verdict", 3),
        ("medverify.finding_codes", "ptp_modifier_prohibited"),
        ("medverify.quarter", ["2026q3"]),
    ],
)
def test_attributes_of_the_wrong_type_are_refused(span, attribute, value):
    span["attributes"][attribute] = value
    with pytest.raises(ImportRefused, match="wrong type"):
        load_incident(ListSource([span]), span["trace_id"])


@pytest.mark.parametrize("trace_id", ["../x", "abc", "G" * 32, "a" * 31 + "?", ""])
def test_a_malformed_trace_id_is_refused_before_any_request(trace_id):
    class Boom:
        def get_trace(self, _):
            raise AssertionError("source must not be called")

    with pytest.raises(ImportRefused, match="trace id"):
        load_incident(Boom(), trace_id)
