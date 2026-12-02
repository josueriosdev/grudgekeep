import hashlib
import json

import pytest
from opentelemetry.semconv.schemas import Schemas
from support import real_claims

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.client import Client, ClientError
from grudgekeep.core.types import CheckRequest
from grudgekeep.telemetry.exporter import (
    CLAIMS_ATTR,
    CLAIMS_SHA_ATTR,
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


def test_request_rebuilds_its_claims():
    claims = real_claims()
    assert CheckRequest.ncci("r", "a", claims).claims() == claims


def test_span_has_no_claim_without_a_key(check_q3, spans_path):
    result, _ = check_q3(CheckRequest.ncci("spans", "nokey", real_claims()))
    span = next(
        s
        for s in read_spans(spans_path)
        if s["attributes"].get("medverify.receipt_sha256") == result.receipt_sha256
    )
    assert CLAIMS_ATTR not in span["attributes"]
    assert CLAIMS_SHA_ATTR not in span["attributes"]


def test_span_carries_a_minimized_claim_and_its_hash(client_q3, store_q3, work_root, key):
    path = work_root / "claims-span.jsonl"
    tracer, provider = make_tracer(path)
    traced_check(
        tracer, client_q3, CheckRequest.ncci("spans", "key", real_claims()), store_q3.load, key
    )
    provider.shutdown()
    [row] = path.read_text().splitlines()
    for original in ("REAL-BENE-777", "REAL-PROV-888", "REAL-CLAIM-999"):
        assert original not in row
    attrs = read_spans(path)[0]["attributes"]
    raw = attrs[CLAIMS_ATTR].encode()
    assert attrs[CLAIMS_SHA_ATTR] == hashlib.sha256(raw).hexdigest()
    claims = json.loads(raw)
    assert [line["code"] for line in claims[0]["lines"]] == ["Y9001", "Y9024"]
    assert claims[0]["lines"][1]["modifiers"] == ["25"]
    assert claims[0]["lines"][0]["beneficiary"].startswith("bene-")


def test_spans_are_posted_to_the_otlp_endpoint(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    tracer, provider = make_tracer(
        tmp_path / "spans.jsonl", otlp_endpoint=f"http://127.0.0.1:{server.server_port}/v1/traces"
    )
    with tracer.start_as_current_span(SPAN_NAME):
        pass
    provider.shutdown()
    server.shutdown()
    assert [path for path, _ in received] == ["/v1/traces"]
    assert SPAN_NAME.encode() in received[0][1]
    assert len(read_spans(tmp_path / "spans.jsonl")) == 1


def test_an_unreachable_viewer_does_not_slow_the_check(tmp_path):
    import time

    path = tmp_path / "spans.jsonl"
    tracer, provider = make_tracer(path, otlp_endpoint="http://127.0.0.1:1/v1/traces")
    started = time.monotonic()
    with tracer.start_as_current_span(SPAN_NAME):
        pass
    elapsed = time.monotonic() - started
    assert len(read_spans(path)) == 1
    assert elapsed < 1
    provider.shutdown()


def _memory_tracer():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("t"), exporter


def test_an_error_span_never_carries_the_error_text(client_q3, key):
    tracer, exporter = _memory_tracer()

    def leaky_receipts(_hash):
        raise RuntimeError("receipt for REAL-BENE-777 REAL-PROV-888 REAL-CLAIM-999 failed")

    with pytest.raises(RuntimeError):
        traced_check(
            tracer,
            client_q3,
            CheckRequest.ncci("spans", "leak", real_claims()),
            leaky_receipts,
            key,
        )
    [span] = exporter.get_finished_spans()
    dumped = span.to_json()
    for original in ("REAL-BENE-777", "REAL-PROV-888", "REAL-CLAIM-999"):
        assert original not in dumped
    assert span.status.status_code.name == "ERROR"
    assert span.status.description == "RuntimeError"
    assert span.events == ()


def test_a_malformed_request_reaches_the_daemon_and_is_refused_there(client_q3, store_q3, key):
    tracer, exporter = _memory_tracer()
    good = CheckRequest.ncci("spans", "bad", real_claims())
    bad = CheckRequest(
        run=good.run,
        attempt=good.attempt,
        checks=good.checks,
        candidate=good.candidate,
        bindings={"ncci_claims": "garbage"},
    )
    with pytest.raises(ClientError):
        traced_check(tracer, client_q3, bad, store_q3.load, key)
    [span] = exporter.get_finished_spans()
    assert CLAIMS_ATTR not in span.attributes
