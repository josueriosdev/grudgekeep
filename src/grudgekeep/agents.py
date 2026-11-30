from __future__ import annotations

from collections.abc import Callable

from grudgekeep.core.types import Claim, NcciLine

CLAIM_DATE = "2026-08-12"
PTP_PAIR = ("Y9001", "Y9024")

Agent = Callable[[], tuple[Claim, ...]]


def buggy_agent() -> tuple[Claim, ...]:
    lines = tuple(NcciLine(code=code, date=CLAIM_DATE) for code in PTP_PAIR)
    return (Claim(name="buggy", lines=lines),)


def fixed_agent() -> tuple[Claim, ...]:
    return (Claim(name="fixed", lines=(NcciLine(code=PTP_PAIR[0], date=CLAIM_DATE),)),)
