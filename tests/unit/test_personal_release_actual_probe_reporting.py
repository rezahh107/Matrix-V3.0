"""Bounded reporting tests: no Git/uv/Windows execution or real user data."""

import json

import pytest

from tools.ci.probe_personal_release_actual_windows import _record_two_version_evidence


class _TemporaryWork:
    """Control exactly when the temporary work resource fails to close."""

    def __init__(self, fail_on_exit=False):
        self.fail_on_exit = fail_on_exit

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.fail_on_exit:
            raise PermissionError("injected cleanup failure")


def test_success_is_recorded_after_cleanup(tmp_path, capsys):
    evidence = {"conclusion": "FAIL", "cases": {}}
    with _record_two_version_evidence(evidence, tmp_path):
        with _TemporaryWork():
            evidence["cases"]["ROLLBACK"] = {"status": "PASS"}
            assert evidence["conclusion"] == "FAIL"
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved == {"conclusion": "PASS", "cases": {"ROLLBACK": {"status": "PASS"}}}
    assert "failure" not in saved
    assert capsys.readouterr().out == ""


def test_cleanup_failure_does_not_record_success(tmp_path):
    evidence = {"conclusion": "FAIL", "cases": {}}
    with pytest.raises(PermissionError, match="injected cleanup failure"):
        with _record_two_version_evidence(evidence, tmp_path):
            with _TemporaryWork(fail_on_exit=True):
                evidence["cases"]["ROLLBACK"] = {"status": "PASS"}
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved["conclusion"] == "FAIL"
    assert saved["failure"]["type"] == "PermissionError"
    assert saved["cases"]["ROLLBACK"]["status"] == "PASS"


def test_operation_failure_reports_fail_and_reraises(tmp_path):
    evidence = {"conclusion": "FAIL", "cases": {}}
    with pytest.raises(ValueError, match="injected operation failure"):
        with _record_two_version_evidence(evidence, tmp_path):
            with _TemporaryWork():
                raise ValueError("injected operation failure")
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved["conclusion"] == "FAIL"
    assert saved["failure"]["type"] == "ValueError"
    assert saved["failure"]["detail"] == "injected operation failure"
