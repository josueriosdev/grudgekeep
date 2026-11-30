from dataclasses import replace
from datetime import date

import pytest

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.types import CheckRequest
from grudgekeep.freshness.outcomes import Outcome, assess, dates_outside, quarter_window
from grudgekeep.replay.bundle import capture, promote
from grudgekeep.replay.runner import ReplayError, ReplayRun, reproduce, retest


@pytest.mark.parametrize(
    "quarter, start, end",
    [
        ("2026q1", date(2026, 1, 1), date(2026, 3, 31)),
        ("2026q3", date(2026, 7, 1), date(2026, 9, 30)),
        ("2026q4", date(2026, 10, 1), date(2026, 12, 31)),
    ],
)
def test_quarter_window(quarter, start, end):
    assert quarter_window(quarter) == (start, end)


def test_bad_quarter_is_refused():
    with pytest.raises(ValueError):
        quarter_window("2026Q5")


def test_dates_outside_the_quarter():
    assert dates_outside(("2026-09-30", "2026-10-01"), "2026q3") == ("2026-10-01",)


@pytest.fixture
def bundle(check_q3, key):
    original, _ = check_q3(CheckRequest.ncci("fresh", "live", buggy_agent()))
    return promote(capture(check_q3, buggy_agent(), original, key, label="ptp", run="fresh"))


def test_q3_bundle_on_q4_rules_is_a_stale_fixture(check_q4, bundle):
    run = reproduce(check_q4, bundle, run="fresh-q4")
    assert run.receipt.quarter == "2026q4"
    assert [d.code for d in run.result.diagnostics] == ["input_invalid"]
    assert assess(run) is Outcome.STALE_FIXTURE


def test_fixed_agent_on_q4_rules_is_stale_not_a_regression(check_q4, bundle):
    assert assess(retest(check_q4, bundle, fixed_agent, run="fresh-q4")) is Outcome.STALE_FIXTURE


def test_same_bundle_on_q3_still_passes(check_q3, bundle):
    assert assess(reproduce(check_q3, bundle, run="fresh-q3")) is Outcome.PASS


def test_new_daemon_build_is_verifier_changed(check_q3, bundle):
    older = replace(
        bundle, baseline=replace(bundle.baseline, engine_build="medverify-daemon 0.1.9 older")
    )
    assert (
        assess(retest(check_q3, older, buggy_agent, run="fresh-build")) is Outcome.VERIFIER_CHANGED
    )


def test_new_rule_tables_are_stale_even_in_the_same_quarter(check_q3, bundle):
    older = replace(bundle, baseline=replace(bundle.baseline, index_digest="0" * 64))
    assert assess(retest(check_q3, older, buggy_agent, run="fresh-index")) is Outcome.STALE_FIXTURE


def test_reproduce_mismatch_with_nothing_changed_is_reported_not_hidden(check_q3, bundle):
    run = reproduce(check_q3, bundle, run="fresh-flaky")
    flipped = ReplayRun(
        bundle=bundle,
        mode="reproduce",
        sent=run.sent,
        target=replace(run.target, verdict="pass", finding_codes=()),
        result=run.result,
        receipt=run.receipt,
    )
    with pytest.raises(ReplayError, match="different verdict"):
        assess(flipped)
