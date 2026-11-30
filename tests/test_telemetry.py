import pytest
from opentelemetry.semconv.schemas import Schemas

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.client import Client, ClientError
from grudgekeep.core.types import CheckRequest
from grudgekeep.telemetry.exporter import (
    SCHEMA_URL,
    SPAN_NAME,
    make_tracer,
    read_spans,
    traced_check,
)


def test_pinned_schema_is_known_to_the_installed_semconv():
    assert SCHEMA_URL in {s.value for s in Schemas}


def test_one_span_per_daemon_call(client_q3, store_q3, work_root):
    path = work_root / "one-span.jsonl"
    tracer, provider = make_tracer(path)
    results = [
        traced_check(tracer, client_q3, CheckRequest.ncci("spans", name, agent()), store_q3.load)[0]
        for name, agent in [("buggy", buggy_agent), ("fixed", fixed_agent)]
    ]
    provider.shutdown()
    spans = read_spans(path)
    assert [s["name"] for s in spans] == [SPAN_NAME, SPAN_NAME]
    assert [s["attributes"]["medverify.receipt_sha256"] for s in spans] == [
        r.receipt_sha256 for r in results
    ]


def test_span_carries_verdict_findings_and_quarter(check_q3, spans_path):
    result, _ = check_q3(CheckRequest.ncci("spans", "attrs", buggy_agent()))
    span = next(
        s
        for s in read_spans(spans_path)
        if s["attributes"].get("medverify.receipt_sha256") == result.receipt_sha256
    )
    attrs = span["attributes"]
    assert attrs["medverify.verdict"] == "fail"
    assert attrs["medverify.finding_codes"] == ["ptp_modifier_prohibited"]
    assert attrs["medverify.quarter"] == "2026q3"
    assert attrs["server.address"] == "127.0.0.1"
    assert span["status"] == "UNSET"
    assert span["schema_url"] == SCHEMA_URL


def test_a_broken_call_is_an_error_span(build, daemon_q3, store_q3, work_root):
    path = work_root / "error-span.jsonl"
    tracer, provider = make_tracer(path)
    with pytest.raises(ClientError):
        traced_check(
            tracer,
            Client(daemon_q3.base_url, "0" * 48),
            CheckRequest.ncci("spans", "bad-token", fixed_agent()),
            store_q3.load,
        )
    provider.shutdown()
    [span] = read_spans(path)
    assert span["status"] == "ERROR"
    assert "medverify.verdict" not in span["attributes"]
