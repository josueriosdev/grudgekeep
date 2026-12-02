import pytest

from grudgekeep.cli import main
from grudgekeep.demo import run_demo


def test_no_command_prints_help(capsys):
    assert main([]) == 2
    assert "demo" in capsys.readouterr().err


def test_demo_refuses_a_missing_checkout(tmp_path, capsys):
    assert main(["demo", "--medverify-dir", str(tmp_path)]) == 2
    assert "not built" in capsys.readouterr().err


def test_demo_runs_the_whole_loop(build, work_root):
    lines: list[str] = []
    steps = run_demo(build, work_root / "demo", say=lines.append)
    assert [s.name for s in steps if not s.ok] == []
    assert {s.name: s.got for s in steps}["replay on 2026q4"] == "stale fixture"
    assert lines[-1] == f"{len(steps)}/{len(steps)} steps as expected"


def test_import_turns_a_viewer_trace_into_a_bundle(
    build, jaeger, client_q3, store_q3, work_root, key, tmp_path, capsys
):
    import time

    from support import real_claims

    from grudgekeep.core.types import CheckRequest
    from grudgekeep.replay.bundle import load
    from grudgekeep.telemetry.exporter import make_tracer, read_spans, traced_check
    from grudgekeep.telemetry.source import JaegerSource, TraceNotFound

    base, otlp = jaeger
    spans = tmp_path / "spans.jsonl"
    tracer, provider = make_tracer(spans, otlp_endpoint=otlp)
    traced_check(
        tracer, client_q3, CheckRequest.ncci("cli", "buggy", real_claims()), store_q3.load, key
    )
    provider.shutdown()
    [row] = read_spans(spans)
    deadline = time.monotonic() + 10
    while True:
        try:
            JaegerSource(base).get_trace(row["trace_id"])
            break
        except TraceNotFound:
            assert time.monotonic() < deadline
            time.sleep(0.2)
    argv = [
        "import",
        row["trace_id"],
        "--jaeger",
        base,
        "--medverify-dir",
        str(build.root),
        "--work-dir",
        str(tmp_path / "work"),
        "--label",
        "ptp_pair",
    ]
    assert main(argv) == 0
    [saved] = (tmp_path / "work" / "bundles").glob("*.json")
    bundle = load(saved)
    assert not bundle.promoted
    assert bundle.observed.finding_codes == ("ptp_modifier_prohibited",)
    assert "REAL-BENE-777" not in saved.read_text()
    assert str(saved) in capsys.readouterr().out


def test_import_of_an_unknown_trace_fails_with_a_message(build, jaeger, tmp_path, capsys):
    argv = ["import", "d" * 32, "--jaeger", jaeger[0], "--medverify-dir", str(build.root)]
    argv += ["--work-dir", str(tmp_path)]
    assert main(argv) == 1
    assert "not found" in capsys.readouterr().err


def test_import_without_a_reachable_viewer_fails_with_a_message(build, tmp_path, capsys):
    argv = ["import", "d" * 32, "--jaeger", "http://127.0.0.1:1", "--medverify-dir"]
    argv += [str(build.root), "--work-dir", str(tmp_path)]
    assert main(argv) == 1
    assert "cannot reach jaeger" in capsys.readouterr().err


def test_import_refuses_a_quarter_it_has_no_daemon_for(build, tmp_path, capsys):
    from grudgekeep.cli import _import
    from grudgekeep.core.types import Claim, NcciLine
    from grudgekeep.replay.bundle import Expectation
    from grudgekeep.replay.importer import ImportRefused, Incident

    incident = Incident(
        "a" * 32,
        (Claim("claim-0123456789abcdef", (NcciLine(code="Y9001", date="2026-08-12"),)),),
        Expectation("pass"),
        "../../escape",
    )
    import argparse

    args = argparse.Namespace(work_dir=tmp_path / "w", label="x")
    with pytest.raises(ImportRefused, match="quarter"):
        _import(build, args, incident)
    assert not (tmp_path / "escape").exists()
    assert not (tmp_path / "w").exists()
