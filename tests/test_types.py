import pytest

from grudgekeep.core.types import CheckResult, Diagnostic


def test_check_result_holds_daemon_fields():
    result = CheckResult(
        verdict="fail",
        diagnostics=(Diagnostic(code="ptp_modifier_prohibited", locator="entry:2"),),
        receipt_sha256="ab" * 32,
        api="medverify.check/v1",
        level="L2",
    )
    assert result.diagnostics[0].code == "ptp_modifier_prohibited"


def test_check_result_is_frozen():
    result = CheckResult("pass", (), "ab" * 32, "medverify.check/v1", "L2")
    with pytest.raises(AttributeError):
        result.verdict = "fail"
