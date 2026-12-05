import io
import re
import sys
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler

import pytest
from support import http_server

from grudgekeep import demo
from grudgekeep.agents import buggy_agent
from grudgekeep.cli import _wants_color, main
from grudgekeep.demo import run_demo
from grudgekeep.incidents.minimize import minimize_claims
from grudgekeep.replay import bundle as bundle_module

SCENE_STEPS = [
    ["buggy agent", "fixed agent"],
    ["receipts verified", "tampered receipt"],
    ["test saved", "ids are fake"],
    ["listed as not promoted", "refused: nothing promoted", "promoted", "listed as promoted"],
    ["pass on 2026q3"],
    ["stale fixture on 2026q4", "fixed agent on 2026q4"],
    ["buggy agent vs test", "fixed agent vs test"],
]


SHOWS = [
    "MedVerify catches the mistake",
    "every verdict is signed; a changed receipt is caught",
    "the failure is now a test with fake ids",
    "nothing is replayed without a person's OK",
    "same input, same rules, same verdict",
    "a rule change flags the test, not the agent",
    "a fix is checked against the saved test (in code for now)",
]
INTRO = [
    "Grudgekeep demo: fake claims, real MedVerify checker",
    "Testing: does an AI billing agent's mistake become a test that keeps",
    "catching it, and notices when the rules change?",
]


def _plain(line):
    return re.sub(r"\033\[[0-9;]*m", "", line)


def _stripped(lines):
    return [_plain(line).strip() for line in lines]


def _fact(lines, label):
    return next(
        line.split(None, 1)[1] for line in _stripped(lines) if line.split(None, 1)[:1] == [label]
    )


def _index(lines, start, after=0):
    return next(
        i for i, line in enumerate(_stripped(lines)) if i >= after and line.startswith(start)
    )


def _assert_all_ok(scenes):
    assert [(s.title, step.name) for s in scenes for step in s.steps if not step.ok] == []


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


@pytest.fixture(scope="module")
def full_story(build, work_root):
    lines: list[str] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(work_root)
        scenes = run_demo(build, work_root / "full", main, say=lines.append, full=True, color=True)
    return scenes, lines


def test_the_demo_tells_seven_scenes_in_order(story):
    scenes, lines, _, _ = story
    headers = [line for line in lines if re.match(r"\d/7  \S", line)]
    assert [h[:3] for h in headers] == ["1/7", "2/7", "3/7", "4/7", "5/7", "6/7", "7/7"]
    assert [[s.name for s in scene.steps] for scene in scenes] == SCENE_STEPS


def test_every_scene_behaves_as_expected(story):
    scenes, lines, _, _ = story
    _assert_all_ok(scenes)
    assert lines[-1] == "7/7 scenes as expected (15/15 checks)"


def test_the_demo_says_what_it_tests(story):
    _, lines, _, _ = story
    assert lines[:3] == INTRO
    assert (
        _fact(lines, "claim") == "Y9001 + Y9024 on 2026-08-12, Q3 rules; the fix bills Y9001 only"
    )


def test_every_scene_says_what_it_shows(story):
    _, lines, _, _ = story
    stripped = _stripped(lines)
    assert [line[8:] for line in stripped if line.startswith("shows   ")] == SHOWS
    recap = _index(lines, "What this showed")
    assert lines[recap + 1 : recap + 8] == [f"  ✓ {text}" for text in SHOWS]


def test_the_default_output_has_no_details_or_colour(story):
    _, lines, _, _ = story
    assert not any("┆" in line or "\033" in line or "port" in line for line in lines)
    assert max(len(line) for line in lines) <= 80


def test_the_demo_without_jaeger_says_it_used_capture(story):
    _, lines, _, _ = story
    assert _fact(lines, "source") == "capture (jaeger not used)"
    assert not any("jaeger trace" in line for line in lines)


def test_scenes_4_to_6_run_the_real_cli_as_printed(story, work_root):
    _, lines, calls, bundles = story
    [saved] = bundles.glob("*.json")
    short = saved.stem[:6]
    shown = [
        re.split(r"\s{2,}", line[2:])[0] for line in _stripped(lines) if line.startswith("✓ $ ")
    ]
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


def test_full_shows_details_under_each_scene(full_story):
    _, lines = full_story
    stripped = _stripped(lines)
    port = _index(lines, "┆ daemon on port")
    assert _index(lines, "1/7") < port < _index(lines, "2/7")
    shows_2 = _index(lines, "shows", _index(lines, "2/7"))
    assert not any(line.startswith("┆") for line in stripped[shows_2 : _index(lines, "3/7")])
    shows_4 = _index(lines, "shows", _index(lines, "4/7"))
    promoted = _index(lines, "┆   promoted ", shows_4)
    assert shows_4 < promoted < _index(lines, "5/7")
    assert "┆ exit 0" in stripped[shows_4 : _index(lines, "5/7")]
    spans = [i for i, line in enumerate(stripped) if re.match(r"┆ \d+ spans in ", line)]
    assert len(spans) == 1 and spans[0] > _index(lines, "What this showed")


def test_colour_marks_checks(full_story):
    _, lines = full_story
    assert all("\033[32m✓" in line for line in lines if "✓" in line)
    assert _plain(lines[-1]) == "7/7 scenes as expected (15/15 checks)"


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


def test_the_demo_command_passes_its_settings_and_exits_1_on_a_wrong_result(
    build, work_root, monkeypatch, capsys
):
    slept: list[float] = []
    monkeypatch.setattr(demo, "sleep", slept.append)
    monkeypatch.setattr(demo, "fixed_agent", buggy_agent)
    argv = ["demo", "--no-jaeger", "--full", "--pause", "0.01", "--medverify-dir", str(build.root)]
    assert main(argv + ["--work-dir", str(work_root / "broken")]) == 1
    raw = capsys.readouterr().out
    out = _stripped(raw.splitlines())
    assert "\033" not in raw
    assert any(line.startswith("┆") for line in out)
    assert any(line.startswith("✗ fixed agent ") and line.endswith("(want pass)") for line in out)
    assert any(line.startswith("✗ fixed agent vs test ") for line in out)
    recap = out[out.index("What this showed") + 1 :][:7]
    assert [line[0] for line in recap] == ["✗", "✓", "✓", "✓", "✓", "✓", "✗"]
    assert "shows   not shown: MedVerify catches the mistake" in out
    assert "shows   every verdict is signed; a changed receipt is caught" in out
    assert out[-1] == "5/7 scenes as expected (13/15 checks)"
    assert slept == [0.01] * 6


def test_the_demo_checks_the_saved_test_has_only_fake_ids(story):
    _, lines, _, _ = story
    [line] = [line for line in _stripped(lines) if line.startswith("✓ ids are fake")]
    assert line.endswith("fake, no originals left")


def test_an_original_id_left_anywhere_in_the_file_fails_the_fake_id_check(tmp_path):
    original = buggy_agent()
    safe = minimize_claims(b"k" * 32, original)
    saved = tmp_path / "test.json"
    saved.write_text('{"label": "synthetic-provider"}')
    assert demo._fake_ids(saved, safe, original) == "original ids kept: synthetic-provider"
    saved.write_text("{}")
    assert demo._fake_ids(saved, safe, original) == "fake, no originals left"


def test_a_saved_test_with_real_ids_fails_the_fake_id_check(build, work_root, monkeypatch):
    monkeypatch.setattr(bundle_module, "minimize_claims", lambda key, claims: claims)
    lines: list[str] = []
    scenes = run_demo(build, work_root / "real-ids", main, say=lines.append)
    assert [step.name for s in scenes for step in s.steps if not step.ok] == ["ids are fake"]
    [failed] = [line for line in _stripped(lines) if line.startswith("✗ ids are fake")]
    assert "not fake: buggy, synthetic-beneficiary, synthetic-provider" in failed
    assert "shows   not shown: the failure is now a test with fake ids" in _stripped(lines)


def test_a_cli_step_fails_when_its_output_does_not_say_it(build, work_root):
    def silent(argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main(argv)

    lines: list[str] = []
    scenes = run_demo(build, work_root / "silent", silent, say=lines.append)
    assert [step.name for s in scenes for step in s.steps if not step.ok] == [
        "listed as not promoted",
        "refused: nothing promoted",
        "promoted",
        "listed as promoted",
        "pass on 2026q3",
        "stale fixture on 2026q4",
    ]
    failed = [line for line in _stripped(lines) if line.startswith("✗ $ grudgekeep")]
    assert len(failed) == 6 and all("(got exit" in line for line in failed)


class _Terminal:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


@pytest.mark.parametrize(
    ("tty", "no_color", "want"),
    [(True, None, True), (True, "1", False), (True, "", True), (False, None, False)],
)
def test_colour_follows_the_terminal_and_no_color(monkeypatch, tty, no_color, want):
    monkeypatch.setattr(sys, "stdout", _Terminal(tty))
    if no_color is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", no_color)
    assert _wants_color() is want


def test_the_demo_does_not_crash_when_the_output_is_ascii_only(build, work_root, monkeypatch):
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", out)
    argv = ["demo", "--no-jaeger", "--medverify-dir", str(build.root)]
    assert main(argv + ["--work-dir", str(work_root / "ascii")]) == 0
    out.flush()
    assert b"\\u2713 buggy agent" in raw.getvalue()


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "soon"])
def test_a_bad_pause_is_refused_before_anything_runs(value, tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["demo", f"--pause={value}", "--work-dir", str(tmp_path / "w")])
    assert stopped.value.code == 2
    assert "argument --pause: must be a number of seconds, 0 or more" in capsys.readouterr().err
    assert not (tmp_path / "w").exists()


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
    assert _fact(lines, "source").startswith("capture (jaeger not reachable")
    assert not any("jaeger trace" in line for line in lines)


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
    assert re.fullmatch(r"jaeger trace [0-9a-f]{32}", _fact(lines, "source"))
    assert lines[-1] == "7/7 scenes as expected (15/15 checks)"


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
    assert _fact(lines, "source") == "capture (trace did not reach jaeger in 1 s)"
    assert not any("jaeger trace" in line for line in lines)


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
    assert _fact(lines, "source").startswith("jaeger trace ")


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
    assert _fact(lines, "source").startswith("capture (jaeger stopped answering")
    assert not any("jaeger trace" in line for line in lines)
