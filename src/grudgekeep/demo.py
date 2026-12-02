from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.client import Client
from grudgekeep.core.daemon import Daemon, MedverifyBuild
from grudgekeep.core.receipts import ReceiptStore, ReceiptVerifier
from grudgekeep.core.types import CheckRequest
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.incidents.minimize import load_or_create_key
from grudgekeep.replay.bundle import Check, capture, promote, save
from grudgekeep.replay.runner import reproduce, retest
from grudgekeep.telemetry.exporter import make_tracer, read_spans, traced_check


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
    client = Client(daemon.base_url, daemon.token)
    store = ReceiptStore(daemon.audit_dir, ReceiptVerifier(build.cli, daemon.public_key_path))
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
) -> list[Step]:
    run = time.strftime("demo-%Y%m%d-%H%M%S")
    work_dir = Path(work_dir).resolve() / run
    spans = work_dir / "spans.jsonl"
    tracer, provider = make_tracer(spans, otlp_endpoint)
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

            bundle = promote(
                capture(check, buggy_agent(), buggy, key, "ptp_pair_billed_together", run)
            )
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
    if otlp_endpoint:
        say(f"buggy check trace id: {recorded[0]['trace_id']}")
    say(f"{sum(s.ok for s in steps)}/{len(steps)} steps as expected")
    return steps
