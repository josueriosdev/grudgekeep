import pytest

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.types import CheckRequest
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.replay.bundle import BundleError, Expectation, capture, load, promote, save
from grudgekeep.replay.runner import ReplayError, reproduce, retest


@pytest.fixture
def captured(check_q3, key):
    original, _ = check_q3(CheckRequest.ncci("incident", "live", buggy_agent()))
    return capture(
        check_q3, buggy_agent(), original, key, label="ptp_pair_billed_together", run="incident"
    )


def test_capture_records_the_failure_and_a_safe_copy(captured):
    assert captured.observed == Expectation("fail", ("ptp_modifier_prohibited",))
    assert captured.expected == Expectation("pass")
    assert captured.baseline.quarter == "2026q3"
    assert not captured.promoted
    assert "synthetic-beneficiary" not in str(captured.to_dict())


def test_bundle_round_trips_through_a_file(captured, tmp_path):
    assert load(save(captured, tmp_path)) == captured


def test_bundle_without_recorded_output_fails_closed(captured, tmp_path):
    data = captured.to_dict()
    data["recorded"] = []
    with pytest.raises(BundleError, match="no recorded agent output"):
        type(captured).from_dict(data)


def test_unpromoted_bundle_is_not_replayed(check_q3, captured):
    with pytest.raises(ReplayError, match="not promoted"):
        reproduce(check_q3, captured, run="replay")


def test_capture_refuses_when_minimizing_changes_the_verdict(check_q3, key):
    original, _ = check_q3(CheckRequest.ncci("incident", "mismatch", fixed_agent()))
    with pytest.raises(BundleError, match="changed the verdict"):
        capture(check_q3, buggy_agent(), original, key, label="x", run="incident")


def test_reproduce_gives_the_recorded_failure(check_q3, captured):
    run = reproduce(check_q3, promote(captured), run="replay")
    assert assess(run) is Outcome.PASS
    assert run.result.verdict == "fail"


def test_fixed_agent_passes_the_saved_test(check_q3, captured):
    assert assess(retest(check_q3, promote(captured), fixed_agent, run="replay")) is Outcome.PASS


def test_buggy_agent_is_an_agent_regression(check_q3, captured):
    run = retest(check_q3, promote(captured), buggy_agent, run="replay")
    assert assess(run) is Outcome.AGENT_REGRESSION


def test_agent_with_no_output_fails_closed(check_q3, captured):
    with pytest.raises(ReplayError, match="no agent output"):
        retest(check_q3, promote(captured), lambda: (), run="replay")


def test_promote_can_set_the_expectation_and_keeps_the_original(captured):
    expected = Expectation("fail", ("ptp_modifier_prohibited",))
    promoted = promote(captured, expected)
    assert (promoted.promoted, promoted.expected) == (True, expected)
    assert (captured.promoted, captured.expected) == (False, Expectation("pass"))
