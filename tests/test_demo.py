import io
import re
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler

import pytest
from support import http_server

from grudgekeep import demo
from grudgekeep.agents import buggy_agent
from grudgekeep.cli import main
from grudgekeep.demo import run_demo

SCENE_STEPS = [
    ["buggy agent", "fixed agent"],
    ["receipts verified", "tampered receipt"],
    ["test saved"],
    ["listed, not promoted", "replay refused before approval", "promoted", "listed, promoted"],
    ["replay on 2026q3"],
    ["replay on 2026q4", "fixed agent on 2026q4"],
    ["buggy agent vs test", "fixed agent vs test"],
]


def _stripped(lines):
    return [line.strip() for line in lines]


@pytest.fixture(scope="module")
def story(build, work_root):
    lines: list[str] = []
    calls: list[list[str]] = []

    def cli(argv):
        calls.append(argv)
        return main(argv)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(demo, "sleep", lambda seconds: lines.append(f"<sleep {seconds}>"))
        patch.chdir(work_root)
        scenes = run_demo(build, work_root / "story", cli, say=lines.append, pause=0.5)
    [bundles] = (work_root / "story").glob("demo-*/bundles")
    return scenes, lines, calls, bundles


def test_the_demo_tells_seven_scenes_in_order(story):
    scenes, lines, _, _ = story
    headers = [line for line in lines if re.match(r"\d/7  \S", line)]
    assert [h[:3] for h in headers] == ["1/7", "2/7", "3/7", "4/7", "5/7", "6/7", "7/7"]
    assert [[s.name for s in scene.steps] for scene in scenes] == SCENE_STEPS


def test_every_scene_behaves_as_expected(story):
    scenes, lines, _, _ = story
    assert [(s.title, step.name) for s in scenes for step in s.steps if not step.ok] == []
    assert lines[-1] == "7/7 scenes as expected (14/14 checks)"


def test_the_demo_without_jaeger_says_it_used_capture(story):
    _, lines, _, _ = story
    assert "test source: capture (jaeger not used)" in _stripped(lines)
    assert not any("trace id" in line for line in lines)


def test_scenes_4_to_6_run_the_real_cli_as_printed(story, work_root):
    _, lines, calls, bundles = story
    [saved] = bundles.glob("*.json")
    short = saved.stem[:6]
    shown = [line for line in _stripped(lines) if line.startswith("$ ")]
    assert shown == [
        "$ grudgekeep list",
        "$ grudgekeep replay",
        f"$ grudgekeep promote {short}",
        "$ grudgekeep list",
        "$ grudgekeep replay",
        "$ grudgekeep replay --quarter 2026q4",
    ]
    assert [call[: call.index("--bundles-dir")] for call in calls] == [
        ["list"],
        ["replay"],
        ["promote", short],
        ["list"],
        ["replay"],
        ["replay", "--quarter", "2026q4"],
    ]
    assert all(work_root / call[call.index("--bundles-dir") + 1] == bundles for call in calls)
    assert f"promoted {saved.stem}" in _stripped(lines)


def test_paths_are_shown_relative_to_the_current_folder(story, work_root):
    _, lines, _, bundles = story
    assert not any(str(work_root) in line for line in lines)
    assert f"files in {bundles.parent.relative_to(work_root)}" in lines


def test_the_demo_pauses_between_scenes(story):
    _, lines, _, _ = story
    marks = [i for i, line in enumerate(lines) if line.startswith("<sleep")]
    assert [lines[i] for i in marks] == ["<sleep 0.5>"] * 6
    after = [next(line for line in lines[i + 1 :] if line.strip()) for i in marks]
    assert [line[:3] for line in after] == ["2/7", "3/7", "4/7", "5/7", "6/7", "7/7"]


def test_the_demo_command_passes_pause_and_exits_1_on_a_wrong_result(
    build, work_root, monkeypatch, capsys
):
    slept: list[float] = []
    monkeypatch.setattr(demo, "sleep", slept.append)
    monkeypatch.setattr(demo, "fixed_agent", buggy_agent)
    argv = ["demo", "--no-jaeger", "--pause", "0.01", "--medverify-dir", str(build.root)]
    assert main(argv + ["--work-dir", str(work_root / "broken")]) == 1
    out = _stripped(capsys.readouterr().out.splitlines())
    assert "FAIL fixed agent: fail" in out
    assert "FAIL fixed agent vs test: agent regression" in out
    assert out[-1] == "5/7 scenes as expected (12/14 checks)"
    assert slept == [0.01] * 6


def test_a_cli_step_fails_when_its_output_does_not_say_it(build, work_root):
    def silent(argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main(argv)

    scenes = run_demo(build, work_root / "silent", silent, say=lambda line: None)
    assert [step.name for s in scenes for step in s.steps if not step.ok] == [
        "listed, not promoted",
        "replay refused before approval",
        "promoted",
        "listed, promoted",
        "replay on 2026q3",
        "replay on 2026q4",
    ]


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "soon"])
def test_a_bad_pause_is_refused_before_anything_runs(value, tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["demo", f"--pause={value}", "--work-dir", str(tmp_path / "w")])
    assert stopped.value.code == 2
    assert "argument --pause: must be a number of seconds, 0 or more" in capsys.readouterr().err
    assert not (tmp_path / "w").exists()


def _assert_all_ok(scenes):
    assert [(s.title, step.name) for s in scenes for step in s.steps if not step.ok] == []


def test_the_demo_falls_back_to_capture_when_jaeger_is_down(build, work_root):
    lines: list[str] = []
    scenes = run_demo(
        build,
        work_root / "demo-down",
        main,
        say=lines.append,
        otlp_endpoint="http://127.0.0.1:1/v1/traces",
        jaeger_url="http://127.0.0.1:1",
    )
    _assert_all_ok(scenes)
    assert any(
        line.startswith("test source: capture (jaeger not reachable") for line in _stripped(lines)
    )
    assert not any("trace id" in line for line in lines)


def test_the_demo_imports_from_the_trace_when_jaeger_is_up(build, jaeger, work_root):
    base, otlp = jaeger
    lines: list[str] = []
    scenes = run_demo(
        build,
        work_root / "demo-jaeger",
        main,
        say=lines.append,
        otlp_endpoint=otlp,
        jaeger_url=base,
    )
    _assert_all_ok(scenes)
    assert any(line.startswith("test source: jaeger trace ") for line in _stripped(lines))
    assert any(line.startswith("buggy check trace id: ") for line in lines)
    assert lines[-1] == "7/7 scenes as expected (14/14 checks)"


def test_the_demo_falls_back_when_the_trace_never_arrives(build, jaeger, work_root, monkeypatch):
    monkeypatch.setattr(demo, "TRACE_WAIT_S", 1)
    lines: list[str] = []
    scenes = run_demo(
        build,
        work_root / "demo-lost",
        main,
        say=lines.append,
        otlp_endpoint="http://127.0.0.1:1/v1/traces",
        jaeger_url=jaeger[0],
    )
    _assert_all_ok(scenes)
    assert "test source: capture (trace did not reach jaeger in 1 s)" in _stripped(lines)
    assert not any("trace id" in line for line in lines)


def _fails_after_one_trace(target, failure):
    served: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            is_trace = self.path.startswith("/api/v3/traces/")
            if is_trace and served:
                status, body = failure, b""
            else:
                try:
                    with urllib.request.urlopen(target + self.path, timeout=5) as response:
                        status, body = response.status, response.read()
                except urllib.error.HTTPError as err:
                    status, body = err.code, err.read()
                if is_trace and status == 200:
                    served.append(self.path)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Proxy


@pytest.mark.parametrize("failure", [404, 500])
def test_the_demo_reads_the_trace_once(build, jaeger, work_root, failure):
    base, otlp = jaeger
    lines: list[str] = []
    with http_server(_fails_after_one_trace(base, failure)) as proxy:
        scenes = run_demo(
            build,
            work_root / f"demo-once-{failure}",
            main,
            say=lines.append,
            otlp_endpoint=otlp,
            jaeger_url=proxy,
        )
    _assert_all_ok(scenes)
    assert any(line.startswith("test source: jaeger trace ") for line in _stripped(lines))


def test_the_demo_falls_back_when_jaeger_stops_answering(build, work_root):
    class HalfUp(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/" else 500)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    lines: list[str] = []
    with http_server(HalfUp) as url:
        scenes = run_demo(
            build,
            work_root / "demo-half",
            main,
            say=lines.append,
            otlp_endpoint="http://127.0.0.1:1/v1/traces",
            jaeger_url=url,
        )
    _assert_all_ok(scenes)
    stripped = _stripped(lines)
    assert any(
        line.startswith("test source: capture (jaeger stopped answering") for line in stripped
    )
    assert not any("trace id" in line for line in lines)
