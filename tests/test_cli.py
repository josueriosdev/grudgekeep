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
