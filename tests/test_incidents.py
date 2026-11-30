import json

from grudgekeep.agents import buggy_agent, fixed_agent
from grudgekeep.core.types import CheckRequest
from grudgekeep.incidents.minimize import load_or_create_key, minimize_claims


def original_values(claims):
    return {c.name for c in claims} | {
        v for c in claims for line in c.lines for v in (line.beneficiary, line.billing_provider)
    }


def test_minimize_is_stable_for_one_key(key):
    assert minimize_claims(key, buggy_agent()) == minimize_claims(key, buggy_agent())


def test_minimize_differs_across_keys(key):
    other = bytes(32)
    assert minimize_claims(key, buggy_agent()) != minimize_claims(other, buggy_agent())


def test_minimize_leaks_no_original_identifier(key):
    claims = buggy_agent()
    text = json.dumps([c.to_dict() for c in minimize_claims(key, claims)])
    assert not any(value in text for value in original_values(claims))


def test_minimize_keeps_dates_codes_and_units(key):
    before = [line for c in buggy_agent() for line in c.lines]
    after = [line for c in minimize_claims(key, buggy_agent()) for line in c.lines]
    assert [(line.date, line.code, line.units, line.setting, line.modifiers) for line in after] == [
        (line.date, line.code, line.units, line.setting, line.modifiers) for line in before
    ]


def test_minimize_keeps_shared_ids_shared(key):
    lines = minimize_claims(key, buggy_agent())[0].lines
    assert len({line.beneficiary for line in lines}) == 1
    assert len({line.billing_provider for line in lines}) == 1


def test_key_file_is_reused_and_private(tmp_path):
    path = tmp_path / "minimize.key"
    first = load_or_create_key(path)
    assert load_or_create_key(path) == first
    assert path.stat().st_mode & 0o077 == 0


def test_minimized_claims_keep_the_daemon_verdict(check_q3, key):
    for name, agent in [("buggy", buggy_agent), ("fixed", fixed_agent)]:
        original, _ = check_q3(CheckRequest.ncci("minimize", f"{name}-orig", agent()))
        safe, _ = check_q3(
            CheckRequest.ncci("minimize", f"{name}-safe", minimize_claims(key, agent()))
        )
        assert safe.verdict == original.verdict
        assert safe.diagnostics == original.diagnostics
