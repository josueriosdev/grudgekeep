import argparse

import pytest
from support import real_claims

from grudgekeep.cli import _save_import, main
from grudgekeep.core.daemon import DaemonError
from grudgekeep.core.types import CheckRequest, Claim, NcciLine
from grudgekeep.demo import run_demo
from grudgekeep.replay.bundle import Expectation, load
from grudgekeep.replay.importer import Incident
from grudgekeep.telemetry.exporter import make_tracer, read_spans, traced_check
from grudgekeep.telemetry.source import JaegerSource, wait_for_trace


def test_no_command_prints_help(capsys):
    assert main([]) == 2
    assert "demo" in capsys.readouterr().err


def test_a_folder_that_is_not_a_checkout_is_a_setup_error(tmp_path, capsys):
    assert main(["demo", "--medverify-dir", str(tmp_path)]) == 2
    assert "not a medverify-fhir checkout" in capsys.readouterr().err


def test_an_unbuilt_checkout_is_a_setup_error(tmp_path, capsys):
    (tmp_path / "Cargo.toml").write_text("")
    assert main(["demo", "--medverify-dir", str(tmp_path)]) == 2
    assert "not built" in capsys.readouterr().err


def test_demo_runs_the_whole_loop(build, work_root):
    lines: list[str] = []
    steps = run_demo(build, work_root / "demo", say=lines.append)
    assert [s.name for s in steps if not s.ok] == []
    assert {s.name: s.got for s in steps}["replay on 2026q4"] == "stale fixture"
    assert lines[-1] == f"{len(steps)}/{len(steps)} steps as expected"


def _import_argv(build, base, trace_id, tmp_path, *extra):
    argv = ["import", trace_id, "--jaeger", base, "--medverify-dir", str(build.root)]
    argv += ["--work-dir", str(tmp_path / "work"), "--bundles-dir", str(tmp_path / "bundles")]
    return argv + list(extra)


def test_import_turns_a_viewer_trace_into_a_bundle(
    build, jaeger, client_q3, store_q3, key, tmp_path, capsys
):
    base, otlp = jaeger
    spans = tmp_path / "spans.jsonl"
    tracer, provider = make_tracer(spans, otlp_endpoint=otlp)
    request = CheckRequest.ncci("cli", "buggy", real_claims())
    traced_check(tracer, client_q3, request, store_q3.load, key)
    provider.shutdown()
    [row] = read_spans(spans)
    wait_for_trace(JaegerSource(base), row["trace_id"])

    assert main(_import_argv(build, base, row["trace_id"], tmp_path, "--label", "ptp_pair")) == 0

    [saved] = (tmp_path / "bundles").glob("*.json")
    bundle = load(saved)
    assert not bundle.promoted
    assert bundle.label == "ptp_pair"
    assert bundle.observed.finding_codes == ("ptp_modifier_prohibited",)
    assert "REAL-BENE-777" not in saved.read_text()
    assert str(saved) in capsys.readouterr().out


def test_import_of_an_unknown_trace_fails_with_a_message(build, jaeger, tmp_path, capsys):
    assert main(_import_argv(build, jaeger[0], "d" * 32, tmp_path)) == 1
    assert "not found" in capsys.readouterr().err


def test_import_without_a_reachable_viewer_fails_with_a_message(build, tmp_path, capsys):
    assert main(_import_argv(build, "http://127.0.0.1:1", "d" * 32, tmp_path)) == 1
    assert "cannot reach jaeger" in capsys.readouterr().err


def test_import_refuses_a_quarter_it_has_no_daemon_for(build, tmp_path):
    claim = Claim("claim-0123456789abcdef", (NcciLine(code="Y9001", date="2026-08-12"),))
    incident = Incident("a" * 32, (claim,), Expectation("pass"), "../../escape")
    args = argparse.Namespace(work_dir=tmp_path / "w", bundles_dir=tmp_path, label="x")
    with pytest.raises(DaemonError, match="quarter"):
        _save_import(build, args, incident)
    assert not (tmp_path / "escape").exists()
    assert not (tmp_path / "w").exists()


def test_doctor_on_an_unbuilt_checkout_lists_each_fix_and_exits_2(tmp_path, capsys):
    (tmp_path / "Cargo.toml").write_text("")
    assert main(["doctor", "--medverify-dir", str(tmp_path)]) == 2
    out = capsys.readouterr().out
    assert "FAIL" in out and "fix: build it as described in" in out


def test_doctor_on_a_built_checkout_passes_and_calls_jaeger_optional(build, capsys):
    argv = ["doctor", "--medverify-dir", str(build.root), "--jaeger", "http://127.0.0.1:1"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out
    assert "warn jaeger: not reachable at http://127.0.0.1:1" in out


def test_doctor_sees_a_running_jaeger(build, jaeger, capsys):
    argv = ["doctor", "--medverify-dir", str(build.root), "--jaeger", jaeger[0]]
    assert main(argv) == 0
    assert "ok   jaeger" in capsys.readouterr().out


def test_the_demo_without_jaeger_says_it_used_capture(build, work_root):
    lines: list[str] = []
    run_demo(build, work_root / "demo-nojaeger", say=lines.append)
    assert "test source: capture (jaeger not used)" in lines
    assert not any("trace id" in line for line in lines)


def test_the_demo_falls_back_to_capture_when_jaeger_is_down(build, work_root):
    lines: list[str] = []
    steps = run_demo(
        build,
        work_root / "demo-down",
        say=lines.append,
        otlp_endpoint="http://127.0.0.1:1/v1/traces",
        jaeger_url="http://127.0.0.1:1",
    )
    assert [s.name for s in steps if not s.ok] == []
    assert any(line.startswith("test source: capture (jaeger not reachable") for line in lines)
    assert not any("trace id" in line for line in lines)


def test_the_demo_imports_from_the_trace_when_jaeger_is_up(build, jaeger, work_root):
    base, otlp = jaeger
    lines: list[str] = []
    steps = run_demo(
        build, work_root / "demo-jaeger", say=lines.append, otlp_endpoint=otlp, jaeger_url=base
    )
    assert [s.name for s in steps if not s.ok] == []
    assert any(line.startswith("test source: jaeger trace ") for line in lines)
    assert lines[-1] == f"{len(steps)}/{len(steps)} steps as expected"


def test_the_demo_falls_back_when_the_trace_never_arrives(build, jaeger, work_root, monkeypatch):
    import grudgekeep.demo as demo

    monkeypatch.setattr(demo, "TRACE_WAIT_S", 1)
    lines: list[str] = []
    steps = run_demo(
        build,
        work_root / "demo-lost",
        say=lines.append,
        otlp_endpoint="http://127.0.0.1:1/v1/traces",
        jaeger_url=jaeger[0],
    )
    assert [s.name for s in steps if not s.ok] == []
    assert "test source: capture (trace did not reach jaeger in 1 s)" in lines
    assert not any("trace id" in line for line in lines)


def test_the_demo_falls_back_when_jaeger_stops_answering(build, work_root):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class HalfUp(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/" else 500)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), HalfUp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    lines: list[str] = []
    try:
        steps = run_demo(
            build,
            work_root / "demo-half",
            say=lines.append,
            otlp_endpoint="http://127.0.0.1:1/v1/traces",
            jaeger_url=f"http://127.0.0.1:{server.server_port}",
        )
    finally:
        server.shutdown()
    assert [s.name for s in steps if not s.ok] == []
    assert any(line.startswith("test source: capture (jaeger stopped answering") for line in lines)
    assert not any("trace id" in line for line in lines)
