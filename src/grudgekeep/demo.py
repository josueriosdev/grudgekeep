from __future__ import annotations

import io
import time
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from typing import Any

from grudgekeep.agents import CLAIM_DATE, PTP_PAIR, buggy_agent, fixed_agent
from grudgekeep.core.daemon import Daemon, MedverifyBuild
from grudgekeep.core.receipts import ReceiptStore
from grudgekeep.core.session import connect
from grudgekeep.core.types import CheckRequest, Claim
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.incidents.minimize import load_or_create_key
from grudgekeep.preflight import jaeger_reachable
from grudgekeep.replay.bundle import Bundle, Check, capture, save
from grudgekeep.replay.importer import FAKE_ID, build_bundle, load_incident
from grudgekeep.replay.library import find
from grudgekeep.replay.runner import retest
from grudgekeep.telemetry.exporter import make_tracer, read_spans, traced_check
from grudgekeep.telemetry.source import (
    JaegerSource,
    TraceNotFound,
    TraceSourceError,
    wait_for_trace,
)

TRACE_WAIT_S = 10
SCENES = 7
LABEL = "ptp_pair"
INTRO = (
    "Grudgekeep demo: fake claims, real MedVerify checker",
    "Testing: does an AI billing agent's mistake become a test that keeps",
    "catching it, and notices when the rules change?",
)
BOLD, DIM, RED, GREEN, CYAN = "1", "2", "31", "32", "36"

Cli = Callable[[list[str]], int]


@dataclass(frozen=True)
class Step:
    name: str
    got: str
    want: str

    @property
    def ok(self) -> bool:
        return self.got == self.want


@dataclass(frozen=True)
class Scene:
    title: str
    shows: str
    steps: tuple[Step, ...]

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps)


class _Story:
    def __init__(
        self, say: Callable[[str], None], pause: float, cli: Cli, full: bool, color: bool
    ) -> None:
        self._say = say
        self._pause = pause
        self._cli = cli
        self._full = full
        self._color = color
        self._title: str | None = None
        self._shows = ""
        self._steps: list[Step] = []
        self._details: list[str] = []
        self._scenes: list[Scene] = []

    def paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self._color else text

    def intro(self) -> None:
        self._say(self.paint(INTRO[0], BOLD))
        for text in INTRO[1:]:
            self._say(text)

    def scene(self, title: str, shows: str) -> None:
        self._close()
        if self._scenes and self._pause:
            sleep(self._pause)
        self._say("")
        self._say(self.paint(f"{len(self._scenes) + 1}/{SCENES}  {title}", BOLD))
        self._title, self._shows = title, shows

    def fact(self, label: str, text: str) -> None:
        self._say(f"     {label:<8}{text}")

    def detail(self, text: str) -> None:
        if self._full:
            self._details.append(text)

    def record(self, name: str, got: object, want: object) -> None:
        self._check(name, str(got), Step(name, str(got), str(want)))

    def command(
        self, name: str, words: list[str], extra: list[str], want_code: int, want_text: str
    ) -> None:
        shown = f"$ grudgekeep {' '.join(words)}"
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = self._cli([*words, *extra])
        seen = "" if want_text in out.getvalue() else f", no {want_text!r}"
        self.detail(shown)
        for text in out.getvalue().splitlines():
            self.detail(f"  {text}")
        self.detail(f"exit {code}")
        self._check(shown, name, Step(name, f"exit {code}{seen}", f"exit {want_code}"))

    def finish(self) -> list[Scene]:
        self._close()
        return self._scenes

    def _check(self, label: str, value: str, step: Step) -> None:
        self._steps.append(step)
        mark = self.paint("✓", GREEN) if step.ok else self.paint("✗", RED)
        line = f"     {mark} {label:<36}  {value}"
        if not step.ok:
            shown = "" if value == step.got else f"got {step.got}, "
            line += f"  ({shown}want {step.want})"
        self._say(line)

    def _close(self) -> None:
        if self._title is None:
            return
        if all(step.ok for step in self._steps):
            self._say(self.paint(f"     shows   {self._shows}", CYAN))
        else:
            self._say(self.paint(f"     shows   not shown: {self._shows}", DIM))
        for text in self._details:
            self._say(self.paint(f"     ┆ {text}", DIM))
        self._scenes.append(Scene(self._title, self._shows, tuple(self._steps)))
        self._title, self._steps, self._details = None, [], []


def _connect(
    build: MedverifyBuild, daemon: Daemon, tracer, key: bytes
) -> tuple[Check, ReceiptStore]:
    client, store = connect(build, daemon)
    return (lambda request: traced_check(tracer, client, request, store.load, key)), store


def _short(path: Path) -> Path:
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path


def _ids(claims: tuple[Claim, ...]) -> list[tuple[str, str]]:
    return [("claim", claim.name) for claim in claims] + [
        (kind, getattr(line, kind))
        for claim in claims
        for line in claim.lines
        for kind in ("beneficiary", "billing_provider")
    ]


def _fake_ids(saved: Path, recorded: tuple[Claim, ...], original: tuple[Claim, ...]) -> str:
    real = sorted({value for kind, value in _ids(recorded) if not FAKE_ID[kind].fullmatch(value)})
    if real:
        return f"not fake: {', '.join(real)}"
    text = saved.read_text()
    kept = sorted({value for _, value in _ids(original) if value in text})
    return f"original ids kept: {', '.join(kept)}" if kept else "fake, no originals left"


def _tampered_copy(source: Path, target: Path) -> Path:
    data = bytearray(source.read_bytes())
    data[-1] ^= 0x01
    target.write_bytes(bytes(data))
    return target


class _Fetched:
    def __init__(self, spans: list[dict[str, Any]]) -> None:
        self._spans = spans

    def get_trace(self, trace_id: str) -> list[dict[str, Any]]:
        return self._spans


def _from_trace(
    source: JaegerSource, spans: Path, provider, check: Check
) -> tuple[Bundle | None, str]:
    provider.force_flush()
    trace_id = read_spans(spans)[0]["trace_id"]
    try:
        spans = wait_for_trace(source, trace_id, TRACE_WAIT_S)
    except TraceNotFound:
        return None, f"trace did not reach jaeger in {TRACE_WAIT_S} s"
    except TraceSourceError as err:
        return None, f"jaeger stopped answering: {err}"
    incident = load_incident(_Fetched(spans), trace_id)
    return build_bundle(incident, check, LABEL), f"jaeger trace {trace_id}"


def run_demo(
    build: MedverifyBuild,
    work_dir: Path,
    cli: Cli,
    say: Callable[[str], None] = print,
    otlp_endpoint: str | None = None,
    jaeger_url: str | None = None,
    pause: float = 0.0,
    full: bool = False,
    color: bool = False,
) -> list[Scene]:
    run = time.strftime("demo-%Y%m%d-%H%M%S")
    work_dir = Path(work_dir).resolve() / run
    spans = work_dir / "spans.jsonl"
    bundles = work_dir / "bundles"
    folder_args = ["--bundles-dir", str(_short(bundles))]
    replay_dir = str(_short(work_dir / "replay"))
    replay_args = [*folder_args, "--medverify-dir", str(build.root), "--work-dir", replay_dir]
    asked = bool(otlp_endpoint and jaeger_url)
    use_jaeger = asked and jaeger_reachable(jaeger_url)
    tracer, provider = make_tracer(spans, otlp_endpoint if use_jaeger else None)
    key = load_or_create_key(work_dir.parent / "minimize.key")
    story = _Story(say, pause, cli, full, color)
    story.intro()

    try:
        with Daemon(build, work_dir / "q3", quarter="2026q3") as q3:
            check, store = _connect(build, q3, tracer, key)
            story.scene(
                "An agent bills two codes that are not allowed together",
                "MedVerify catches the mistake",
            )
            story.fact(
                "claim",
                f"{' + '.join(PTP_PAIR)} on {CLAIM_DATE}, Q3 rules; "
                f"the fix bills {PTP_PAIR[0]} only",
            )
            story.detail(f"daemon on port {q3.port}")
            buggy, _ = check(CheckRequest.ncci(run, "buggy", buggy_agent()))
            story.record(
                "buggy agent",
                f"{buggy.verdict} {','.join(buggy.finding_codes)}",
                "fail ptp_modifier_prohibited",
            )
            fixed, _ = check(CheckRequest.ncci(run, "fixed", fixed_agent()))
            story.record("fixed agent", fixed.verdict, "pass")

            story.scene(
                "MedVerify signs every verdict",
                "every verdict is signed; a changed receipt is caught",
            )
            receipts = [store.path(r.receipt_sha256) for r in (buggy, fixed)]
            verified = sum(map(store.verifier.verify, receipts))
            story.record(
                "receipts verified",
                f"{verified} of {len(receipts)}",
                f"{len(receipts)} of {len(receipts)}",
            )
            tampered = _tampered_copy(receipts[0], work_dir / "tampered.cose")
            story.record(
                "tampered receipt",
                "accepted" if store.verifier.verify(tampered) else "rejected",
                "rejected",
            )

            story.scene(
                "The failure becomes a safe test",
                "the failure is now a test with fake ids",
            )
            bundle = None
            how = f"jaeger not reachable at {jaeger_url}" if asked else "jaeger not used"
            if use_jaeger:
                bundle, how = _from_trace(JaegerSource(jaeger_url), spans, provider, check)
            if bundle is None:
                bundle = capture(check, buggy_agent(), buggy, key, LABEL, run)
                how = f"capture ({how})"
            saved = save(bundle, bundles)
            story.fact("source", how)
            story.record(
                "test saved",
                f"{bundle.observed.verdict} {','.join(bundle.observed.finding_codes)}",
                "fail ptp_modifier_prohibited",
            )
            story.record(
                "ids are fake",
                _fake_ids(saved, bundle.recorded, buggy_agent()),
                "fake, no originals left",
            )
            story.detail(f"saved {saved.name}, not promoted yet")

            story.scene(
                "A person approves it",
                "nothing is replayed without a person's OK",
            )
            story.command(
                "listed as not promoted", ["list"], folder_args, 0, f"{bundle.id}  not promoted"
            )
            story.command(
                "refused: nothing promoted", ["replay"], replay_args, 1, "no promoted tests"
            )
            story.command(
                "promoted", ["promote", bundle.id[:6]], folder_args, 0, f"promoted {bundle.id}"
            )
            story.command("listed as promoted", ["list"], folder_args, 0, f"{bundle.id}  promoted")
            bundle = find(bundles, bundle.id)

            story.scene("The test still holds", "same input, same rules, same verdict")
            story.command(
                "pass on 2026q3",
                ["replay"],
                replay_args,
                0,
                f"{bundle.id}  {LABEL}  on 2026q3: pass",
            )

            story.scene(
                "The rules change",
                "a rule change flags the test, not the agent",
            )
            story.command(
                "stale fixture on 2026q4",
                ["replay", "--quarter", "2026q4"],
                replay_args,
                1,
                f"{bundle.id}  {LABEL}  on 2026q4: stale fixture",
            )
            with Daemon(build, work_dir / "q4", quarter="2026q4") as q4:
                q4_check, _ = _connect(build, q4, tracer, key)
                story.record(
                    "fixed agent on 2026q4",
                    assess(retest(q4_check, bundle, fixed_agent, run)).value,
                    Outcome.STALE_FIXTURE.value,
                )

            story.scene(
                "A fix is checked against the saved test",
                "a fix is checked against the saved test (in code for now)",
            )
            story.record(
                "buggy agent vs test",
                assess(retest(check, bundle, buggy_agent, run)).value,
                Outcome.AGENT_REGRESSION.value,
            )
            story.record(
                "fixed agent vs test",
                assess(retest(check, bundle, fixed_agent, run)).value,
                Outcome.PASS.value,
            )
    finally:
        provider.shutdown()

    scenes = story.finish()
    say("")
    say(story.paint("What this showed", BOLD))
    for scene in scenes:
        mark = story.paint("✓", GREEN) if scene.ok else story.paint("✗", RED)
        say(f"  {mark} {scene.shows}")
    if full:
        say(story.paint(f"     ┆ {len(read_spans(spans))} spans in {_short(spans)}", DIM))
    say(f"files in {_short(work_dir)}")
    checks = [step for scene in scenes for step in scene.steps]
    say(
        f"{sum(s.ok for s in scenes)}/{len(scenes)} scenes as expected "
        f"({sum(c.ok for c in checks)}/{len(checks)} checks)"
    )
    return scenes
