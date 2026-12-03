from __future__ import annotations

import io
import time
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from typing import Any

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.daemon import Daemon, MedverifyBuild
from grudgekeep.core.receipts import ReceiptStore
from grudgekeep.core.session import connect
from grudgekeep.core.types import CheckRequest
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.incidents.minimize import load_or_create_key
from grudgekeep.preflight import jaeger_reachable
from grudgekeep.replay.bundle import Bundle, Check, capture, save
from grudgekeep.replay.importer import build_bundle, load_incident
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
    steps: tuple[Step, ...]

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps)


class _Story:
    def __init__(self, say: Callable[[str], None], pause: float, cli: Cli) -> None:
        self._say = say
        self._pause = pause
        self._cli = cli
        self._title: str | None = None
        self._steps: list[Step] = []
        self._scenes: list[Scene] = []

    def scene(self, title: str, about: str) -> None:
        self._close()
        if self._scenes and self._pause:
            sleep(self._pause)
        self._say("")
        self._say(f"{len(self._scenes) + 1}/{SCENES}  {title}")
        self.line(about)
        self._title = title

    def line(self, text: str) -> None:
        self._say(f"     {text}")

    def record(self, name: str, got: object, want: object) -> None:
        self._steps.append(step := Step(name, str(got), str(want)))
        self.line(f"{'ok  ' if step.ok else 'FAIL'} {name}: {step.got}")

    def command(
        self, name: str, words: list[str], extra: list[str], want_code: int, want_text: str
    ) -> None:
        self.line(f"$ grudgekeep {' '.join(words)}")
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = self._cli([*words, *extra])
        for text in out.getvalue().splitlines():
            self.line(f"  {text}")
        seen = "" if want_text in out.getvalue() else f", no {want_text!r}"
        self.record(name, f"exit {code}{seen}", f"exit {want_code}")

    def finish(self) -> list[Scene]:
        self._close()
        return self._scenes

    def _close(self) -> None:
        if self._title is not None:
            self._scenes.append(Scene(self._title, tuple(self._steps)))
            self._title, self._steps = None, []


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
    story = _Story(say, pause, cli)

    try:
        with Daemon(build, work_dir / "q3", quarter="2026q3") as q3:
            check, store = _connect(build, q3, tracer, key)
            story.scene(
                "An agent bills two codes that are not allowed together",
                f"MedVerify checks the claim on the 2026 Q3 rules (daemon on port {q3.port}).",
            )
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
                "Each check leaves a signed receipt. One changed byte breaks it.",
            )
            receipts = [store.path(r.receipt_sha256) for r in (buggy, fixed)]
            story.record(
                "receipts verified", sum(map(store.verifier.verify, receipts)), len(receipts)
            )
            tampered = _tampered_copy(receipts[0], work_dir / "tampered.cose")
            story.record(
                "tampered receipt",
                "accepted" if store.verifier.verify(tampered) else "rejected",
                "rejected",
            )

            story.scene(
                "The failure becomes a safe test",
                "Patient, provider and claim ids become fake ones. The verdict stays the same.",
            )
            bundle = None
            how = f"jaeger not reachable at {jaeger_url}" if asked else "jaeger not used"
            if use_jaeger:
                bundle, how = _from_trace(JaegerSource(jaeger_url), spans, provider, check)
            if bundle is None:
                use_jaeger = False
                bundle = capture(check, buggy_agent(), buggy, key, LABEL, run)
                how = f"capture ({how})"
            saved = save(bundle, bundles)
            story.line(f"test source: {how}")
            story.record(
                "test saved",
                f"{bundle.observed.verdict} {','.join(bundle.observed.finding_codes)}",
                "fail ptp_modifier_prohibited",
            )
            story.line(f"saved {saved.name}, not promoted yet")

            story.scene(
                "A person approves it",
                "A saved test is never replayed until a person promotes it.",
            )
            story.command(
                "listed, not promoted", ["list"], folder_args, 0, f"{bundle.id}  not promoted"
            )
            story.command(
                "replay refused before approval", ["replay"], replay_args, 1, "no promoted tests"
            )
            story.command(
                "promoted", ["promote", bundle.id[:6]], folder_args, 0, f"promoted {bundle.id}"
            )
            story.command("listed, promoted", ["list"], folder_args, 0, f"{bundle.id}  promoted")
            bundle = find(bundles, bundle.id)

            story.scene("The test still holds", "Same input, same rules, same verdict.")
            story.command(
                "replay on 2026q3",
                ["replay"],
                replay_args,
                0,
                f"{bundle.id}  {LABEL}  on 2026q3: pass",
            )

            story.scene(
                "The rules change",
                "On 2026 Q4 rules the test is flagged stale, not blamed on the agent.",
            )
            story.command(
                "replay on 2026q4",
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
                "Code only for now (retest): the buggy agent is caught, the fixed one passes.",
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
    recorded = read_spans(spans)
    say("")
    say(f"{len(recorded)} spans in {_short(spans)}")
    if use_jaeger:
        say(f"buggy check trace id: {recorded[0]['trace_id']}")
    say(f"files in {_short(work_dir)}")
    checks = [step for scene in scenes for step in scene.steps]
    say(
        f"{sum(s.ok for s in scenes)}/{len(scenes)} scenes as expected "
        f"({sum(c.ok for c in checks)}/{len(checks)} checks)"
    )
    return scenes
