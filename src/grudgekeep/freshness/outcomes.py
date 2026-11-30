from __future__ import annotations

import calendar
import re
from datetime import date
from enum import StrEnum

from grudgekeep.replay.runner import ReplayError, ReplayRun

QUARTER = re.compile(r"^(\d{4})q([1-4])$")


class Outcome(StrEnum):
    PASS = "pass"
    STALE_FIXTURE = "stale fixture"
    VERIFIER_CHANGED = "verifier changed"
    AGENT_REGRESSION = "agent regression"


def quarter_window(quarter: str) -> tuple[date, date]:
    match = QUARTER.match(quarter)
    if not match:
        raise ValueError(f"bad quarter: {quarter!r}")
    year, last_month = int(match.group(1)), 3 * int(match.group(2))
    start = date(year, last_month - 2, 1)
    end = date(year, last_month, calendar.monthrange(year, last_month)[1])
    return start, end


def dates_outside(dates: tuple[str, ...], quarter: str) -> tuple[str, ...]:
    start, end = quarter_window(quarter)
    return tuple(d for d in dates if not start <= date.fromisoformat(d) <= end)


def assess(run: ReplayRun) -> Outcome:
    if run.target.matches(run.result):
        return Outcome.PASS
    baseline, receipt = run.bundle.baseline, run.receipt
    dates = tuple(line.date for claim in run.sent for line in claim.lines)
    if dates_outside(dates, receipt.quarter) or (
        receipt.quarter,
        receipt.index_digest,
        receipt.policy_digest,
    ) != (baseline.quarter, baseline.index_digest, baseline.policy_digest):
        return Outcome.STALE_FIXTURE
    if receipt.engine_build != baseline.engine_build:
        return Outcome.VERIFIER_CHANGED
    if run.mode == "reproduce":
        raise ReplayError(
            f"bundle {run.bundle.id}: same input, rules and build gave a different verdict"
        )
    return Outcome.AGENT_REGRESSION
