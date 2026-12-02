from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.daemon import Daemon, MedverifyBuild
from grudgekeep.core.receipts import ReceiptStore
from grudgekeep.core.session import connect
from grudgekeep.core.types import CheckRequest
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.incidents.minimize import load_or_create_key
from grudgekeep.preflight import jaeger_reachable
from grudgekeep.replay.bundle import Check, capture, promote, save
from grudgekeep.replay.importer import build_bundle, load_incident
from grudgekeep.replay.runner import reproduce, retest
from grudgekeep.telemetry.exporter import make_tracer, read_spans, traced_check
from grudgekeep.telemetry.source import (
    JaegerSource,
    TraceNotFound,
    TraceSourceError,
    wait_for_trace,
)

TRACE_WAIT_S = 10


@dataclass(frozen=True)
class Step:
    name: str
    got: str
    want: str

    @property
    def ok(self) -> bool:
        return self.got == self.want


def _connect(
    build: MedverifyBuild, daemon: Daemon, tracer, key: bytes
) -> tuple[Check, ReceiptStore]:
    client, store = connect(build, daemon)
    return (lambda request: traced_check(tracer, client, request, store.load, key)), store


def _tampered_copy(source: Path, target: Path) -> Path:
    data = bytearray(source.read_bytes())
    data[-1] ^= 0x01
    target.write_bytes(bytes(data))
    return target


def run_demo(
    build: MedverifyBuild,
    work_dir: Path,
    say: Callable[[str], None] = print,
    otlp_endpoint: str | None = None,
    jaeger_url: str | None = None,
) -> list[Step]:
    run = time.strftime("demo-%Y%m%d-%H%M%S")
    work_dir = Path(work_dir).resolve() / run
    spans = work_dir / "spans.jsonl"
    asked = bool(otlp_endpoint and jaeger_url)
    use_jaeger = asked and jaeger_reachable(jaeger_url)
    tracer, provider = make_tracer(spans, otlp_endpoint if use_jaeger else None)
    key = load_or_create_key(work_dir.parent / "minimize.key")
    steps: list[Step] = []

    def record(name: str, got: object, want: object) -> None:
        steps.append(step := Step(name, str(got), str(want)))
        say(f"{'ok  ' if step.ok else 'FAIL'} {name}: {step.got}")

    try:
        with Daemon(build, work_dir / "q3", quarter="2026q3") as q3:
            check, store = _connect(build, q3, tracer, key)
            say(f"daemon 2026q3 on port {q3.port}")
            buggy, _ = check(CheckRequest.ncci(run, "buggy", buggy_agent()))
            record(
                "buggy agent",
                f"{buggy.verdict} {','.join(buggy.finding_codes)}",
                "fail ptp_modifier_prohibited",
            )
            fixed, _ = check(CheckRequest.ncci(run, "fixed", fixed_agent()))
            record("fixed agent", fixed.verdict, "pass")

            receipts = [store.path(r.receipt_sha256) for r in (buggy, fixed)]
            record("receipts verified", sum(map(store.verifier.verify, receipts)), len(receipts))
            tampered = _tampered_copy(receipts[0], work_dir / "tampered.cose")
            record(
                "tampered receipt",
                "accepted" if store.verifier.verify(tampered) else "rejected",
                "rejected",
            )

            label = "ptp_pair_billed_together"
            bundle = None
            if use_jaeger:
                provider.force_flush()
                trace_id = read_spans(spans)[0]["trace_id"]
                source = JaegerSource(jaeger_url)
                try:
                    wait_for_trace(source, trace_id, TRACE_WAIT_S)
                except TraceNotFound:
                    use_jaeger = False
                    why = f"trace did not reach jaeger in {TRACE_WAIT_S} s"
                except TraceSourceError as err:
                    use_jaeger = False
                    why = f"jaeger stopped answering: {err}"
                else:
                    bundle = build_bundle(load_incident(source, trace_id), check, label)
                    say(f"test source: jaeger trace {trace_id}")
            else:
                why = f"jaeger not reachable at {jaeger_url}" if asked else "jaeger not used"
            if bundle is None:
                bundle = capture(check, buggy_agent(), buggy, key, label, run)
                say(f"test source: capture ({why})")
            record(
                "test saved",
                f"{bundle.observed.verdict} {','.join(bundle.observed.finding_codes)}",
                "fail ptp_modifier_prohibited",
            )
            bundle = promote(bundle)
            saved = save(bundle, work_dir / "bundles")
            say(f"saved safe test {saved.name}: ids replaced, same verdict")

            record(
                "replay on 2026q3", assess(reproduce(check, bundle, run)).value, Outcome.PASS.value
            )
            record(
                "buggy agent vs test",
                assess(retest(check, bundle, buggy_agent, run)).value,
                Outcome.AGENT_REGRESSION.value,
            )
            record(
                "fixed agent vs test",
                assess(retest(check, bundle, fixed_agent, run)).value,
                Outcome.PASS.value,
            )

        with Daemon(build, work_dir / "q4", quarter="2026q4") as q4:
            check, _ = _connect(build, q4, tracer, key)
            say(f"daemon 2026q4 on port {q4.port}")
            record(
                "replay on 2026q4",
                assess(reproduce(check, bundle, run)).value,
                Outcome.STALE_FIXTURE.value,
            )
            record(
                "fixed agent on 2026q4",
                assess(retest(check, bundle, fixed_agent, run)).value,
                Outcome.STALE_FIXTURE.value,
            )
    finally:
        provider.shutdown()

    recorded = read_spans(spans)
    say(f"{len(recorded)} spans in {spans}")
    if use_jaeger:
        say(f"buggy check trace id: {recorded[0]['trace_id']}")
    say(f"{sum(s.ok for s in steps)}/{len(steps)} steps as expected")
    return steps
