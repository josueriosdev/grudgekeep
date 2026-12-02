import json
from dataclasses import replace

import pytest
from support import fake_bundle, real_claims

from grudgekeep.cli import main
from grudgekeep.core.types import CheckRequest
from grudgekeep.replay.bundle import Expectation, capture, save
from grudgekeep.replay.library import find


def _run(command, tmp_path, *extra):
    return main([command, *extra, "--bundles-dir", str(tmp_path)])


def test_list_with_nothing_saved(tmp_path, capsys):
    assert _run("list", tmp_path) == 0
    assert "no saved tests" in capsys.readouterr().out


def test_list_shows_each_test_and_its_state(tmp_path, capsys):
    save(fake_bundle("aaaa1111", promoted=True, label="first_one"), tmp_path)
    save(fake_bundle("bbbb2222", label="second_one"), tmp_path)
    assert _run("list", tmp_path) == 0
    lines = capsys.readouterr().out.splitlines()
    first = next(line for line in lines if "aaaa1111" in line)
    second = next(line for line in lines if "bbbb2222" in line)
    assert "first_one" in first and "promoted" in first and "not promoted" not in first
    assert "second_one" in second and "not promoted" in second
    assert "2026q3" in first and "fail" in first


def test_list_stops_on_a_broken_file(tmp_path, capsys):
    (tmp_path / "bad.json").write_text("{nope")
    assert _run("list", tmp_path) == 1
    assert "bad.json" in capsys.readouterr().err


def test_promote_marks_the_test_and_keeps_it(tmp_path, capsys):
    save(fake_bundle("abcd1234"), tmp_path)
    assert _run("promote", tmp_path, "abcd") == 0
    assert "promoted abcd1234" in capsys.readouterr().out
    assert find(tmp_path, "abcd1234").promoted
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_promote_twice_is_harmless(tmp_path, capsys):
    save(fake_bundle("abcd1234", promoted=True), tmp_path)
    assert _run("promote", tmp_path, "abcd1234") == 0
    assert "already promoted" in capsys.readouterr().out


def test_promote_refuses_unknown_and_ambiguous_ids(tmp_path, capsys):
    save(fake_bundle("abcd1234"), tmp_path)
    save(fake_bundle("abcd9999"), tmp_path)
    assert _run("promote", tmp_path, "zzzz") == 1
    assert "no saved test" in capsys.readouterr().err
    assert _run("promote", tmp_path, "abcd") == 1
    assert "more than one" in capsys.readouterr().err


@pytest.fixture
def saved(check_q3, key, tmp_path):
    original, _ = check_q3(CheckRequest.ncci("cli", "orig", real_claims()))
    bundle = capture(check_q3, real_claims(), original, key, label="ptp_pair", run="cli")
    save(bundle, tmp_path)
    return bundle, tmp_path


@pytest.fixture
def promoted(saved):
    bundle, tmp_path = saved
    assert _run("promote", tmp_path, bundle.id) == 0
    return bundle, tmp_path


def _replay(build, tmp_path, *extra):
    argv = ["replay", *extra, "--bundles-dir", str(tmp_path), "--medverify-dir", str(build.root)]
    return main(argv + ["--work-dir", str(tmp_path / "work")])


def test_replay_of_a_promoted_test_passes(build, promoted, capsys):
    bundle, tmp_path = promoted
    capsys.readouterr()
    assert _replay(build, tmp_path) == 0
    out = capsys.readouterr().out
    assert f"{bundle.id}  ptp_pair  on 2026q3: pass" in out
    assert "1/1 passed" in out


def test_replay_on_new_rules_is_a_stale_fixture_and_fails_the_run(build, promoted, capsys):
    _, tmp_path = promoted
    capsys.readouterr()
    assert _replay(build, tmp_path, "--quarter", "2026q4") == 1
    assert "on 2026q4: stale fixture" in capsys.readouterr().out


def test_replay_of_one_test_by_id_prefix(build, promoted, capsys):
    bundle, tmp_path = promoted
    capsys.readouterr()
    assert _replay(build, tmp_path, bundle.id[:6]) == 0
    assert bundle.id in capsys.readouterr().out


def test_replay_skips_unpromoted_tests_and_says_so(build, promoted, capsys):
    _, tmp_path = promoted
    save(fake_bundle("ffff0000"), tmp_path)
    capsys.readouterr()
    assert _replay(build, tmp_path) == 0
    out = capsys.readouterr().out
    assert "skipped 1 not promoted" in out
    assert "ffff0000" not in out.split("skipped")[0]


def test_replay_of_one_unpromoted_test_is_refused(build, saved, capsys):
    bundle, tmp_path = saved
    assert _replay(build, tmp_path, bundle.id) == 1
    assert "not promoted" in capsys.readouterr().err


def test_replay_with_nothing_promoted_fails_instead_of_passing(build, saved, capsys):
    _, tmp_path = saved
    assert _replay(build, tmp_path) == 1
    assert "no promoted tests" in capsys.readouterr().err


def test_replay_reports_a_test_whose_verdict_changed_and_goes_on(build, promoted, capsys):
    bundle, tmp_path = promoted
    liar = replace(bundle, id="0000aaaa", observed=Expectation("pass"), promoted=True)
    save(liar, tmp_path)
    capsys.readouterr()
    assert _replay(build, tmp_path) == 1
    out = capsys.readouterr().out
    assert "0000aaaa" in out and "different verdict" in out
    assert f"{bundle.id}  ptp_pair  on 2026q3: pass" in out
    assert "1/2 passed" in out


def test_replay_refuses_a_quarter_with_no_daemon(build, promoted, capsys):
    _, tmp_path = promoted
    capsys.readouterr()
    assert _replay(build, tmp_path, "--quarter", "../escape") == 1
    assert "quarter" in capsys.readouterr().err
    assert not (tmp_path / "work").exists()


def test_promote_never_writes_outside_the_bundles_folder(tmp_path, capsys):
    folder = tmp_path / "bundles"
    path = save(fake_bundle("abcd1234"), folder)
    data = json.loads(path.read_text())
    data["id"] = "../../escape"
    path.write_text(json.dumps(data))
    assert main(["promote", "abcd", "--bundles-dir", str(folder)]) == 1
    assert "id" in capsys.readouterr().err
    assert not (tmp_path / "escape.json").exists()
    assert [p.name for p in folder.glob("*.json")] == ["abcd1234.json"]


@pytest.mark.parametrize("value", ["false", "yes", 1])
def test_a_hand_edited_promoted_value_never_reaches_a_daemon(build, tmp_path, capsys, value):
    path = save(fake_bundle("abcd1234"), tmp_path)
    data = json.loads(path.read_text())
    data["promoted"] = value
    path.write_text(json.dumps(data))
    assert _replay(build, tmp_path) == 1
    assert "promoted" in capsys.readouterr().err
    assert not (tmp_path / "work").exists()
