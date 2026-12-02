import time

from grudgekeep.core.types import Claim, NcciLine
from grudgekeep.replay.bundle import Baseline, Bundle, Expectation
from grudgekeep.telemetry.source import TraceNotFound, TraceSource


def real_claims() -> tuple[Claim, ...]:
    lines = tuple(
        NcciLine(
            code=code,
            date="2026-08-12",
            beneficiary="REAL-BENE-777",
            billing_provider="REAL-PROV-888",
            modifiers=("25",) if code == "Y9024" else (),
        )
        for code in ("Y9001", "Y9024")
    )
    return (Claim(name="REAL-CLAIM-999", lines=lines),)


def fake_bundle(bundle_id: str, promoted: bool = False, label: str = "ptp") -> Bundle:
    claim = Claim(
        name="claim-0123456789abcdef",
        lines=(
            NcciLine(
                code="Y9001",
                date="2026-08-12",
                beneficiary="bene-0123456789abcdef",
                billing_provider="prov-0123456789abcdef",
            ),
        ),
    )
    return Bundle(
        id=bundle_id,
        label=label,
        recorded=(claim,),
        observed=Expectation("fail", ("ptp_modifier_prohibited",)),
        expected=Expectation("pass"),
        baseline=Baseline("2026q3", "i" * 8, "p" * 8, "build", "r" * 8),
        promoted=promoted,
    )


def wait_for_trace(source: TraceSource, trace_id: str, seconds: float = 10) -> list[dict]:
    deadline = time.monotonic() + seconds
    while True:
        try:
            return source.get_trace(trace_id)
        except TraceNotFound:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
