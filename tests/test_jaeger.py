import subprocess
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from jaeger_runner import VERSION, find_binary
from support import http_server, not_http_server, real_claims

from grudgekeep.core.types import CheckRequest
from grudgekeep.telemetry.exporter import (
    CLAIMS_ATTR,
    SCHEMA_URL,
    SPAN_NAME,
    make_tracer,
    read_spans,
    traced_check,
)
from grudgekeep.telemetry.source import (
    JaegerSource,
    TraceNotFound,
    TraceSourceError,
    wait_for_trace,
)


@pytest.fixture
def exported(jaeger, client_q3, store_q3, work_root, key):
    base, otlp = jaeger
    path = work_root / "jaeger-spans.jsonl"
    tracer, provider = make_tracer(path, otlp_endpoint=otlp)
    result, _ = traced_check(
        tracer, client_q3, CheckRequest.ncci("jaeger", "live", real_claims()), store_q3.load, key
    )
    provider.shutdown()
    local = next(
        s
        for s in read_spans(path)
        if s["attributes"]["medverify.receipt_sha256"] == result.receipt_sha256
    )
    return JaegerSource(base), local, result


def test_a_span_reads_back_from_jaeger_equal_to_the_local_one(exported):
    source, local, _ = exported
    [remote] = wait_for_trace(source, local["trace_id"])
    assert remote["name"] == SPAN_NAME
    assert remote["span_id"] == local["span_id"]
    assert remote["schema_url"] == SCHEMA_URL
    assert remote["attributes"] == local["attributes"]
    assert CLAIMS_ATTR in remote["attributes"]


def test_an_unknown_trace_is_not_found(jaeger):
    with pytest.raises(TraceNotFound):
        JaegerSource(jaeger[0]).get_trace("f" * 32)


class SignInPage(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<html>sign in</html>"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_a_page_that_is_not_json_is_a_source_error():
    with http_server(SignInPage) as url, pytest.raises(TraceSourceError, match="not JSON"):
        JaegerSource(url).get_trace("f" * 32)


def test_a_port_that_does_not_speak_http_is_a_source_error():
    with not_http_server() as url, pytest.raises(TraceSourceError, match="cannot reach jaeger"):
        JaegerSource(url).get_trace("f" * 32)


@pytest.mark.parametrize("url", ["http://local host", "jaeger"])
def test_a_malformed_address_is_a_source_error(url):
    with pytest.raises(TraceSourceError, match="cannot reach jaeger"):
        JaegerSource(url).get_trace("f" * 32)


ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("where", ["tools folder", "release folder", "binary"])
def test_jaeger_dir_finds_the_binary(tmp_path, monkeypatch, where):
    binary = tmp_path / "jaeger-2.23.0-darwin-arm64" / "jaeger"
    binary.parent.mkdir()
    binary.write_bytes(b"jaeger")
    path = {"tools folder": tmp_path, "release folder": binary.parent, "binary": binary}[where]
    monkeypatch.setenv("GRUDGEKEEP_JAEGER_DIR", str(path))
    assert find_binary(ROOT) == binary


def test_a_jaeger_dir_without_jaeger_finds_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("GRUDGEKEEP_JAEGER_DIR", str(tmp_path))
    assert find_binary(ROOT) is None


def test_the_jaeger_binary_is_the_pinned_version(jaeger_binary):
    out = subprocess.run(
        [str(jaeger_binary), "version"], capture_output=True, text=True, check=True
    )
    assert f"v{VERSION}" in out.stdout + out.stderr


def test_a_passing_span_with_no_findings_reads_back_equal(
    jaeger, client_q3, store_q3, work_root, key
):
    from grudgekeep.agents import fixed_agent

    base, otlp = jaeger
    path = work_root / "jaeger-pass.jsonl"
    tracer, provider = make_tracer(path, otlp_endpoint=otlp)
    traced_check(
        tracer, client_q3, CheckRequest.ncci("jaeger", "pass", fixed_agent()), store_q3.load, key
    )
    provider.shutdown()
    [local] = read_spans(path)
    assert local["attributes"]["medverify.finding_codes"] == []
    [remote] = wait_for_trace(JaegerSource(base), local["trace_id"])
    assert remote["attributes"] == local["attributes"]


def test_a_binary_with_the_wrong_hash_is_not_trusted(tmp_path):
    from jaeger_runner import PINNED_SHA256, verified

    fake = tmp_path / "jaeger-2.23.0-darwin-arm64" / "jaeger"
    fake.parent.mkdir()
    fake.write_bytes(b"not jaeger")
    assert not verified(fake)
    assert "jaeger-2.23.0-darwin-arm64" in PINNED_SHA256


def test_the_pinned_binary_matches_its_release_hash(jaeger_binary):
    from jaeger_runner import verified

    assert verified(jaeger_binary)
