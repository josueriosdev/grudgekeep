import pytest
from support import not_http_server

from grudgekeep import preflight
from grudgekeep.preflight import blockers, run_checks


def _by_name(checks):
    return {c.name: c for c in checks}


def test_a_missing_checkout_blocks_with_a_fix(monkeypatch):
    monkeypatch.setattr(preflight, "locate_medverify", lambda: None)
    checks = run_checks(None, None)
    [found] = [c for c in checks if c.name == "medverify-fhir"]
    assert not found.ok and found.required
    assert "--medverify-dir" in found.fix and "GRUDGEKEEP_MEDVERIFY_DIR" in found.fix
    assert {c.name for c in checks} == {"python", "uv", "medverify-fhir"}


def test_a_folder_without_cargo_toml_is_not_a_checkout(tmp_path):
    checks = run_checks(tmp_path, None)
    [found] = [c for c in checks if c.name == "medverify-fhir"]
    assert not found.ok and "not a medverify-fhir checkout" in found.detail
    assert {c.name for c in checks} == {"python", "uv", "medverify-fhir"}


def test_an_unbuilt_checkout_names_every_missing_piece_with_its_fix(tmp_path):
    (tmp_path / "Cargo.toml").write_text("")
    names = {c.name: c for c in run_checks(tmp_path, None) if not c.ok and c.required}
    assert set(names) == {
        "daemon binary",
        "receipt checker",
        "ICD-10 table",
        "NCCI tables 2026q3",
        "NCCI tables 2026q4",
    }
    for check in names.values():
        assert "not built" in check.detail
        assert check.fix == "build it as described in the medverify-fhir README"


def test_an_old_python_blocks(tmp_path):
    checks = run_checks(tmp_path, None, python=(3, 11))
    assert not _by_name(checks)["python"].ok
    assert "python" in {c.name for c in blockers(checks)}


def test_a_missing_uv_is_only_a_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight.shutil, "which", lambda _: None)
    check = _by_name(run_checks(tmp_path, None))["uv"]
    assert not check.ok and not check.required
    assert "uv" not in {c.name for c in blockers([check])}


def test_jaeger_is_not_checked_unless_asked(tmp_path):
    assert "jaeger" not in _by_name(run_checks(tmp_path, None))


def test_an_unreachable_jaeger_is_optional_and_never_a_blocker(tmp_path):
    check = _by_name(run_checks(tmp_path, "http://127.0.0.1:1"))["jaeger"]
    assert not check.ok and not check.required
    assert check.fix == preflight.FIX_JAEGER
    assert check not in blockers([check])


def test_a_built_checkout_has_no_blockers(build):
    assert blockers(run_checks(build.root, None)) == []


def test_a_running_jaeger_is_ok(build, jaeger):
    check = _by_name(run_checks(build.root, jaeger[0]))["jaeger"]
    assert check.ok
    assert preflight.jaeger_reachable(jaeger[0])


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:1",
        "not a url",
        "",
        "file:///etc/hosts",
        "ftp://127.0.0.1/",
        "http://local host/",
    ],
)
def test_jaeger_reachable_is_false_for_a_bad_address(url):
    assert not preflight.jaeger_reachable(url)


def test_jaeger_reachable_is_false_when_the_port_does_not_speak_http():
    with not_http_server() as url:
        assert not preflight.jaeger_reachable(url)


def test_a_missing_second_table_is_still_a_blocker(build, tmp_path):
    import shutil

    (tmp_path / "Cargo.toml").write_text("")
    for piece in (build.daemon, build.cli, build.icd10_set):
        target = tmp_path / piece.relative_to(build.root)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    for quarter in ("2026q3", "2026q4"):
        folder = tmp_path / build.index_dir(quarter).relative_to(build.root)
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(build.index_dir(quarter) / "ncci_ptp.bin", folder / "ncci_ptp.bin")
    failed = {c.name: c for c in blockers(run_checks(tmp_path, None))}
    assert set(failed) == {"NCCI tables 2026q3", "NCCI tables 2026q4"}
    assert "ncci_mue.bin" in failed["NCCI tables 2026q3"].detail


def test_the_fix_points_to_the_checkout_s_own_build_doc(tmp_path):
    (tmp_path / "Cargo.toml").write_text("")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "LAYER1.md").write_text("")
    [daemon] = [c for c in run_checks(tmp_path, None) if c.name == "daemon binary"]
    assert daemon.fix == f"build it as described in {tmp_path / 'docs' / 'LAYER1.md'}"


def _git(folder, *args):
    import subprocess

    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def test_a_checkout_at_another_commit_is_a_warning_not_a_blocker(tmp_path):
    (tmp_path / "Cargo.toml").write_text("")
    _git(tmp_path, "init", "-q")
    _git(
        tmp_path,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    checks = run_checks(tmp_path, None)
    version = _by_name(checks)["medverify-fhir version"]
    assert not version.ok and not version.required
    assert preflight.MEDVERIFY_TESTED in version.detail
    assert version not in blockers(checks)


def test_a_checkout_without_git_cannot_tell_its_version(tmp_path):
    (tmp_path / "Cargo.toml").write_text("")
    version = _by_name(run_checks(tmp_path, None))["medverify-fhir version"]
    assert not version.ok and not version.required
    assert "cannot tell" in version.detail


def test_the_local_checkout_is_the_tested_commit(build):
    version = _by_name(run_checks(build.root, None))["medverify-fhir version"]
    assert version.ok, version.detail


def test_a_folder_that_does_not_exist_is_not_found(tmp_path):
    [found] = [c for c in run_checks(tmp_path / "nope", None) if c.name == "medverify-fhir"]
    assert not found.ok and found.detail.startswith("not found")


def test_a_checkout_inside_another_repo_does_not_borrow_its_commit(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(
        tmp_path,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    inner = tmp_path / "medverify-fhir"
    inner.mkdir()
    (inner / "Cargo.toml").write_text("")
    version = _by_name(run_checks(inner, None))["medverify-fhir version"]
    assert "cannot tell" in version.detail
