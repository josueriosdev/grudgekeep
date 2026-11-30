from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from grudgekeep.agents import Agent
from grudgekeep.core.types import CheckRequest, CheckResult, Claim, Receipt, has_lines
from grudgekeep.replay.bundle import Bundle, Check, Expectation

Mode = Literal["reproduce", "retest"]


class ReplayError(RuntimeError):
    pass


@dataclass(frozen=True)
class ReplayRun:
    bundle: Bundle
    mode: Mode
    sent: tuple[Claim, ...]
    target: Expectation
    result: CheckResult
    receipt: Receipt


def _send(
    check: Check, bundle: Bundle, mode: Mode, claims: tuple[Claim, ...], run: str
) -> ReplayRun:
    if not bundle.promoted:
        raise ReplayError(f"bundle {bundle.id} is not promoted")
    if not has_lines(claims):
        raise ReplayError(f"bundle {bundle.id}: no agent output to send")
    target = bundle.observed if mode == "reproduce" else bundle.expected
    result, receipt = check(CheckRequest.ncci(run, f"{mode}-{bundle.id}", claims))
    return ReplayRun(bundle, mode, claims, target, result, receipt)


def reproduce(check: Check, bundle: Bundle, run: str) -> ReplayRun:
    return _send(check, bundle, "reproduce", bundle.recorded, run)


def retest(check: Check, bundle: Bundle, agent: Agent, run: str) -> ReplayRun:
    return _send(check, bundle, "retest", agent(), run)
