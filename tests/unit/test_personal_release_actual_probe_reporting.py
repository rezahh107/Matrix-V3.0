"""Bounded reporting tests: no Git/uv/Windows execution or real user data."""

import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import pytest

from tools.ci.probe_personal_release_actual_windows import (
    _n2_rejection_witness,
    _record_two_version_evidence,
    _record_v020_qualification,
    _register_v020_case,
)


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
    with _record_two_version_evidence(evidence, tmp_path), _TemporaryWork():
        evidence["cases"]["ROLLBACK"] = {"status": "PASS"}
        assert evidence["conclusion"] == "FAIL"
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved == {"conclusion": "PASS", "cases": {"ROLLBACK": {"status": "PASS"}}}
    assert "failure" not in saved
    assert capsys.readouterr().out == ""


def test_cleanup_failure_does_not_record_success(tmp_path):
    evidence = {"conclusion": "FAIL", "cases": {}}
    with (
        pytest.raises(PermissionError, match="injected cleanup failure"),
        _record_two_version_evidence(evidence, tmp_path),
        _TemporaryWork(fail_on_exit=True),
    ):
        evidence["cases"]["ROLLBACK"] = {"status": "PASS"}
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved["conclusion"] == "FAIL"
    assert saved["failure"]["type"] == "PermissionError"
    assert saved["cases"]["ROLLBACK"]["status"] == "PASS"


def test_operation_failure_reports_fail_and_reraises(tmp_path):
    evidence = {"conclusion": "FAIL", "cases": {}}
    with (
        pytest.raises(ValueError, match="injected operation failure"),
        _record_two_version_evidence(evidence, tmp_path),
        _TemporaryWork(),
    ):
        raise ValueError("injected operation failure")
    saved = json.loads((tmp_path / "two-version-upgrade.json").read_text(encoding="utf-8"))
    assert saved["conclusion"] == "FAIL"
    assert saved["failure"]["type"] == "ValueError"
    assert saved["failure"]["detail"] == "injected operation failure"


# Independent expected identities and descriptions from the selected v0.2.0
# contract and original producer assertions, not from the candidate's validator.
EXPECTED = {
    "BASELINE": "real old tag/commit, status, worktree and app.main start",
    "PERSISTED_BASELINE": "v0.1.0 real schema, run + FK metric, JSON, native and INI settings",
    "N1": "dirty checkout refused; active tag/data and tracked mutation preserved",
    "N2": "three separately verified tag rejection causes, active state and synthetic data preserved",
    "N3": "tag/source mismatch and independently injected root uv.lock mismatch refused",
    "N4": "actual uv sync failed offline; previous active release preserved",
    "N5": "independent backup-destination failure safely refused",
    "N6": "independent invalid SQLite refused without deleting source",
    "UPGRADE": "real Git+uv activation, distinct candidate worktree and two app.main launches",
    "PERSISTENCE": "SQLite integrity/FK/rows, JSON, INI, native Windows QSettings, external hash",
    "WORKTREES": "old source worktree retained with exact released commit",
    "RECOVERY": "SQLite preactivation backup restored into separate synthetic copy",
    "N7": "intentional record mutation detected; candidate DB unchanged",
    "N8": "old code selection succeeds; incompatible copied schema is still incompatible",
    "ROLLBACK": "old code reselected; data restoration not implied or performed",
}
REJECTIONS = {
    "malformed": ("bad-version", "Select an explicit approved tag shaped vMAJOR.MINOR.PATCH"),
    "missing": ("v9.9.9", "Command failed: git fetch"),
    "lightweight": ("v0.9.0", "Only annotated, immutable release tags are supported"),
}
ABSENT_REF = "refs/tags/v9.9.9"
ABSENT_ERROR = f"couldn't find remote ref {ABSENT_REF}"


def _trace() -> list[dict[str, object]]:
    return [
        {"event": "start", "sid": "fetch", "argv": ["git", "fetch", "--no-tags", "origin",
                                                   f"{ABSENT_REF}:{ABSENT_REF}"]},
        {"event": "error", "sid": "fetch", "msg": ABSENT_ERROR},
        {"event": "exit", "sid": "fetch", "code": 128},
    ]


def _result(message: str, code: int = 1) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["Matrix-Personal.cmd"], code, "",
                                       f"PERSONAL RELEASE FAILED: {message}\n")


def _evidence() -> dict[str, object]:
    # Synthetic structural witnesses exercise the report contract, not Windows.
    variants = {
        variant: {"tag": tag, "exit_code": 1, "rejection": message,
                  "fixture_verified": True, "active_state_unchanged": True,
                  "persisted_data_unchanged": True}
        for variant, (tag, message) in REJECTIONS.items()
    }
    variants["missing"].update({"git_error": ABSENT_ERROR, "git_exit_code": 128})
    return {"conclusion": "FAIL", "cases": {}, "n2_variants": variants}


def _record(case: str) -> dict[str, object]:
    return {"status": "PASS", "oracle": EXPECTED[case]}


def _complete(evidence: dict[str, object], *, omit: str = "") -> None:
    for case in EXPECTED:
        if case != omit:
            _register_v020_case(evidence, case, _record(case))


def _mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value


def _saved(path: Path) -> dict[str, object]:
    return _mapping(json.loads((path / "two-version-upgrade.json").read_text(encoding="utf-8")))


def _failed(path: Path, message: str) -> dict[str, object]:
    report = _saved(path)
    assert report["conclusion"] == "FAIL"
    assert message in str(_mapping(report["failure"])["detail"])
    return report


def test_v020_008_p1_exact_complete_set_passes_after_cleanup(tmp_path: Path) -> None:
    evidence = _evidence()

    @contextmanager
    def observed_cleanup() -> Iterator[None]:
        yield
        assert evidence["conclusion"] == "FAIL"
        assert not (tmp_path / "two-version-upgrade.json").exists()

    with _record_v020_qualification(evidence, tmp_path), observed_cleanup():
        _complete(evidence)
        assert evidence["conclusion"] == "FAIL"
    report = _saved(tmp_path)
    assert report["conclusion"] == "PASS"
    assert len(_mapping(report["cases"])) == 15 and set(_mapping(report["cases"])) == set(EXPECTED)
    assert report["cases"] == {case: _record(case) for case in EXPECTED}
    assert "failure" not in report


def test_v020_008_n1_missing_case(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="membership"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence, omit="N6")
    assert "N6" not in _mapping(_failed(tmp_path, "membership")["cases"])


def test_v020_008_n2_empty_set(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="membership"), _record_v020_qualification(evidence, tmp_path):
        pass
    assert _failed(tmp_path, "membership")["cases"] == {}


@pytest.mark.parametrize("status", ["FAIL", "SKIP", "UNKNOWN"])
def test_v020_008_n3_non_pass(tmp_path: Path, status: str) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="N6"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence, omit="N6")
        _register_v020_case(evidence, "N6", _record("N6") | {"status": status})
    assert _mapping(_mapping(_failed(tmp_path, "N6")["cases"])["N6"])["status"] == status


@pytest.mark.parametrize("invalid", [None, {}, {"status": "PASS"},
    {"status": "PASS", "oracle": ""}, {"status": "PASS", "oracle": " "},
    {"status": "PASS", "oracle": "PASS"}, {"status": "PASS", "oracle": EXPECTED["N1"]}],
    ids=["malformed", "empty-record", "missing-oracle", "empty-oracle", "blank-oracle",
         "placeholder", "wrong-case-oracle"])
def test_v020_008_n4_invalid_record(tmp_path: Path, invalid: object) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="N6"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
        # Corrupt the report independently of registration to challenge final validation.
        _mapping(evidence["cases"])["N6"] = invalid
    assert _mapping(_failed(tmp_path, "N6")["cases"])["N6"] == invalid


def test_v020_008_n4_incomplete_n2_witness(tmp_path: Path) -> None:
    evidence = _evidence()
    with (pytest.raises(AssertionError, match="Missing-tag witness lacks specific Git rejection"),
          _record_v020_qualification(evidence, tmp_path)):
        _complete(evidence)
        del _mapping(_mapping(evidence["n2_variants"])["missing"])["git_error"]
    _failed(tmp_path, "Missing-tag")


def test_v020_008_n5_extra_registration(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="Unknown"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
        _register_v020_case(evidence, "EXTRA", _record("N1"))
    assert set(_mapping(_failed(tmp_path, "Unknown")["cases"])) == set(EXPECTED)


def test_v020_008_n5_extra_final_record(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="membership"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
        _mapping(evidence["cases"])["EXTRA"] = _record("N1")
    assert "EXTRA" in _mapping(_failed(tmp_path, "membership")["cases"])


def test_v020_008_n6_duplicate_complete_membership(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(AssertionError, match="Duplicate"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
        _register_v020_case(evidence, "N2", _record("N2"))
    assert set(_mapping(_failed(tmp_path, "Duplicate")["cases"])) == set(EXPECTED)


def test_v020_008_n7_duplicate_cannot_overwrite(tmp_path: Path) -> None:
    evidence = _evidence()
    original = _record("N2") | {"status": "FAIL"}
    with pytest.raises(AssertionError, match="Duplicate"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence, omit="N2")
        _register_v020_case(evidence, "N2", original)
        _register_v020_case(evidence, "N2", _record("N2"))
    assert _mapping(_failed(tmp_path, "Duplicate")["cases"])["N2"] == original


def test_v020_008_n8_operation_failure(tmp_path: Path) -> None:
    evidence = _evidence()
    with pytest.raises(ValueError, match="original"), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
        raise ValueError("original operation failure")
    report = _failed(tmp_path, "original operation failure")
    assert _mapping(report["failure"])["type"] == "ValueError"
    assert set(_mapping(report["cases"])) == set(EXPECTED)


def test_v020_008_n9_cleanup_failure(tmp_path: Path) -> None:
    evidence = _evidence()
    with (pytest.raises(PermissionError, match="cleanup"),
          _record_v020_qualification(evidence, tmp_path), _TemporaryWork(fail_on_exit=True)):
        _complete(evidence)
    report = _failed(tmp_path, "injected cleanup failure")
    assert _mapping(report["failure"])["type"] == "PermissionError"
    assert set(_mapping(report["cases"])) == set(EXPECTED)


@pytest.mark.parametrize("variant", list(REJECTIONS))
def test_v020_009_correct_cause(variant: str) -> None:
    tag, message = REJECTIONS[variant]
    witness = _n2_rejection_witness(variant, _result(message), events=_trace())
    assert witness["tag"] == tag and witness["exit_code"] == 1
    assert witness["rejection"] == message
    if variant == "missing":
        assert witness["git_error"] == ABSENT_ERROR and witness["git_exit_code"] == 128


@pytest.mark.parametrize("variant", list(REJECTIONS))
def test_v020_009_wrong_cause_same_exit_and_prefix(variant: str) -> None:
    with pytest.raises(AssertionError, match="incorrect rejection cause"):
        _n2_rejection_witness(variant, _result("Unrelated operation failure"), events=_trace())


@pytest.mark.parametrize("kind", ["wrong-error", "wrong-process", "wrong-argv", "zero-exit", "no-trace"])
def test_v020_009_missing_tag_rejects_generic_fetch_failure(kind: str) -> None:
    events = deepcopy(_trace())
    if kind == "wrong-error":
        events[1]["msg"] = "could not read remote repository"
    elif kind == "wrong-process":
        events[1]["sid"] = "other"
    elif kind == "wrong-argv":
        events[0]["argv"] = ["git", "status"]
    elif kind == "zero-exit":
        events[2]["code"] = 0
    else:
        events = []
    with pytest.raises(AssertionError, match="Missing-tag rejection"):
        _n2_rejection_witness("missing", _result("Command failed: git fetch"), events=events)
