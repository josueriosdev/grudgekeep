import json

import pytest
from support import fake_bundle

from grudgekeep.replay.bundle import BundleError, save
from grudgekeep.replay.library import find, load_all


def test_a_missing_folder_has_no_bundles(tmp_path):
    assert load_all(tmp_path / "nope") == []


def test_bundles_load_sorted_by_id(tmp_path):
    for bundle_id in ("bbbb", "aaaa", "cccc"):
        save(fake_bundle(bundle_id), tmp_path)
    assert [b.id for b in load_all(tmp_path)] == ["aaaa", "bbbb", "cccc"]


def test_a_broken_file_is_an_error_naming_the_file(tmp_path):
    save(fake_bundle("aaaa"), tmp_path)
    (tmp_path / "bad.json").write_text("{not json")
    with pytest.raises(BundleError, match="bad.json"):
        load_all(tmp_path)


def test_a_file_in_the_wrong_format_is_an_error(tmp_path):
    (tmp_path / "old.json").write_text(json.dumps({"format": "other"}))
    with pytest.raises(BundleError, match="old.json"):
        load_all(tmp_path)


def test_find_by_id_and_by_unique_prefix(tmp_path):
    save(fake_bundle("abcd1234"), tmp_path)
    save(fake_bundle("ffff0000"), tmp_path)
    assert find(tmp_path, "abcd1234").id == "abcd1234"
    assert find(tmp_path, "abc").id == "abcd1234"


def test_find_refuses_an_unknown_id(tmp_path):
    save(fake_bundle("abcd1234"), tmp_path)
    with pytest.raises(BundleError, match="no saved test"):
        find(tmp_path, "zzzz")


def test_find_refuses_an_ambiguous_prefix(tmp_path):
    save(fake_bundle("abcd1234"), tmp_path)
    save(fake_bundle("abcd9999"), tmp_path)
    with pytest.raises(BundleError, match="more than one"):
        find(tmp_path, "abcd")


def test_find_refuses_an_empty_id(tmp_path):
    save(fake_bundle("abcd1234"), tmp_path)
    with pytest.raises(BundleError, match="no saved test"):
        find(tmp_path, "")


@pytest.mark.parametrize("bad_id", ["../escape", "a/b", "", "ABCD", "abc.json", "x" * 5])
def test_a_bundle_id_that_is_not_hex_is_refused_on_load(tmp_path, bad_id):
    path = save(fake_bundle("abcd1234"), tmp_path)
    data = json.loads(path.read_text())
    data["id"] = bad_id
    path.write_text(json.dumps(data))
    with pytest.raises(BundleError, match="id"):
        load_all(tmp_path)


@pytest.mark.parametrize("bad_id", ["../escape", "a/b", ""])
def test_save_refuses_an_id_that_could_leave_the_folder(tmp_path, bad_id):
    with pytest.raises(BundleError, match="id"):
        save(fake_bundle(bad_id), tmp_path / "bundles")
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.parametrize("value", ["false", "true", "yes", 1, 0, None, [], {}])
def test_promoted_must_be_a_real_boolean(tmp_path, value):
    path = save(fake_bundle("abcd1234"), tmp_path)
    data = json.loads(path.read_text())
    data["promoted"] = value
    path.write_text(json.dumps(data))
    with pytest.raises(BundleError, match="promoted"):
        load_all(tmp_path)
