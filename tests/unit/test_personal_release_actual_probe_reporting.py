"""Bounded reporting tests: no Git/uv/Windows execution or real user data."""

import ast
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

from tools.ci import (
    personal_v020_witnesses as witness,
    probe_personal_release_actual_windows as probe,
)
from tools.ci.probe_personal_release_actual_windows import (
    _n2_rejection_witness,
    _record_two_version_evidence,
    _record_v020_qualification as _actual_record_v020_qualification,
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
    return {"conclusion": "FAIL", "cases": {}, "n2_variants": variants, **_new_witnesses()}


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


OLD = "a" * 40
NEW = "b" * 40
SNAP = "20261129T010203123456Z_v0.1.0_to_v0.2.0"
OLDER = "20261128T010203123456Z_v0.1.0_to_v0.2.0"
SETTINGS = {"enable_history_metrics": True, "d4_user_setting": "preserved"}
DBS = {"smart_alloc_current.sqlite": 2.0, "smart_alloc_1405.sqlite": 1.0}


IDENTITY = {
    "scenario": "published-v0.1.0-to-candidate-v0.2.0",
    "source": {"old_commit": OLD, "candidate_commit": NEW, "candidate_tree": "f" * 40,
               "old_tag_object": "e" * 40, "candidate_version": "0.2.0", "python_pin": "3.11"},
    "environment": "github-hosted-windows-disposable",
    "invocation": {"GITHUB_RUN_ID": "100", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_JOB": "current-head-flaky-ui", "RUNNER_ENVIRONMENT": "github-hosted"},
    "runtime": {"windows": "synthetic-only", "python": "3.11"},
}
NATIVE_EXPECTED = {"diagnostics_ratio": 0.55, "fallback_ratio": 0.28}
NATIVE_OBSERVED = {"namespaces": ["YourOrganization/MentorAllocation", "YourOrg/AllocationApp"],
                   "native": True, "theme_preference": "dark", "theme_mode": "dark",
                   "palette_window": "#191b1d", "diagnostics_visible": True,
                   "saved_layout": True, "diagnostics_ratio": 0.55}


def _data(metric: float) -> dict[str, object]:
    # Independent structural report fixture. Not a Windows observation or a real DB.
    stamp = "2026-01-01T00:00:00.000000Z"
    runs, metrics, summaries, traces, qa = [], [], [], [], []
    for index, uuid in enumerate(("d4-upgrade-synthetic", "d4-other-synthetic")):
        rid = index + 1
        runs.append([rid, uuid, stamp, stamp, "synthetic", "synthetic", "allocate", None, None,
                     "{}", "{}", rid, rid, 0, None, None, "success", f"synthetic-{metric}-{index}"])
        metrics.append([rid, rid, "D4.synthetic", metric + 10 * index])
        summaries.append([rid, rid, "D4.synthetic.qa", "info", rid])
        payload = json.dumps({"columns": ["synthetic_value", "synthetic_uuid"], "index": [0], "data": [[rid, uuid]]})
        traces.append([rid, payload, None, None])
        qa.append([rid, payload, payload, None])
    tables = {"schema_meta": [[1, 13, "1.0.3", "1.0.2", stamp]], "runs": runs,
              "run_metrics": metrics, "qa_summary": summaries, "trace_snapshots": traces,
              "qa_snapshots": qa, "roster_sources": [[1, "students", "synthetic-roster.xlsx", stamp, "1405"]],
              "year_meta": [[1, "1405" if metric == 1.0 else "current", stamp]],
              "reference_meta": [["groupcodes", stamp, "builtin:ssot", 33, "builtin:ssot", None, None],
                                 ["schools", stamp, "synthetic", 2, "synthetic-v1", "synthetic-schools.xlsx", stamp]],
              "groupcodes": [[n, "synthetic", 1, "synthetic", 1, None, None, None] for n in range(1, 34)],
              "schools": [[900001, "synthetic-school-A", 0, 1, 1, "synthetic-v1", "synthetic-schools.xlsx", "2026-01-01"],
                          [900002, "synthetic-school-B", 1, 0, 1, "synthetic-v1", "synthetic-schools.xlsx", "2026-01-01"]]}
    return {"integrity": "ok", "foreign_keys": [], "schema": 13,
            "runs": [["d4-upgrade-synthetic", "success"]], "metrics": [["D4.synthetic", metric]], "tables": tables}


def _expected_databases() -> dict[str, dict]:
    return {name: _data(metric) for name, metric in DBS.items()}


@contextmanager
def _record_v020_qualification(evidence: dict, report_dir: Path, expected: dict | None = None):
    # Expected values are a fresh independent fixture, not sourced from mutable evidence.
    with _actual_record_v020_qualification(evidence, report_dir, deepcopy(IDENTITY),
                                           _expected_databases() if expected is None else expected,
                                           deepcopy(NATIVE_EXPECTED)):
        yield


def _new_witnesses() -> dict[str, object]:
    # Deliberately fabricated only as unit-test inputs, never as CI runtime evidence.
    facts = {
        "N1": {"cause": "dirty checkout", "dirty_status": "M README.md", "local_edit_sha256": "c" * 64},
        "N3-tag": {"cause": "Requested release version differs from package version", "tag": "v0.2.1", "source_version": "0.2.0", "source_sha": NEW},
        "N3-lock": {"cause": "uv.lock project version disagrees with pyproject.toml", "tag": "v0.2.2", "source_version": "0.2.2", "lock_version": "0.2.0", "source_sha": "d" * 40},
        "N4": {"cause": "offline dependency cache miss", "offline": True, "cache_empty_before": True, "cache_diagnostic": "wasn't found in the cache", "offline_diagnostic": "network connectivity is disabled"},
        "N5": {"cause": "obstructed snapshot destination", "errno": 20, "winerror": None, "exception": "NotADirectoryError", "destination": SNAP},
        "N6": {"cause": "file is not a database", "partial_snapshot": OLDER, "completion_marker": False, "corrupt_source_sha256": "e" * 64},
        "N8": {"cause": "SchemaVersionMismatchError", "exception": "SchemaVersionMismatchError", "expected": 13, "actual": 999},
    }
    for value in facts.values():
        value.update(exit_code=1, active_state_unchanged=True, persisted_data_unchanged=True)
    consumers = {}
    for stage in ("baseline", "candidate", "restart", "rollback"):
        version, sha = ("0.1.0", OLD) if stage in {"baseline", "rollback"} else ("0.2.0", NEW)
        consumers[stage] = {"database": "smart_alloc_current.sqlite", "source": f"v{version}--{sha[:12]}",
            "consumer": "app.ui.main_window", "version": version, "exit_code": 0, "schema": 13,
            "run": ["d4-upgrade-synthetic", "success"], "metrics": [["D4.synthetic", 2.0]], "setting": True}
    databases = _expected_databases()
    for value in consumers.values():
        value["material_rows"] = {k: deepcopy(databases["smart_alloc_current.sqlite"]["tables"][k])
                                  for k in ("runs", "run_metrics", "qa_summary")}
        value["native_settings"] = deepcopy(NATIVE_OBSERVED)
    return {**deepcopy(IDENTITY), "causal_witnesses": facts,
            "semantic_expected": deepcopy(databases),
            "semantic_stages": {stage: deepcopy(databases) for stage in consumers},
            "native_expected": deepcopy(NATIVE_EXPECTED),
            "native_seed": deepcopy(NATIVE_OBSERVED) | {"saved_layout": False, "layout_written": True, "fallback_ratio": 0.28},
            "consumers": consumers, "recovery": {"before": [OLDER], "after": [OLDER, SNAP],
            "snapshot": SNAP, "completion_marker": True, "files": sorted(set(DBS) | {"README.txt", "user_settings.json"}),
            "settings": SETTINGS.copy(), "recovered": deepcopy(databases), "backup": deepcopy(databases),
            "activation_sha": NEW, "old_tag": "v0.1.0", "new_tag": "v0.2.0"}}


@pytest.mark.parametrize("message,wrong", [
    ("Local edits/untracked files in synthetic; move or back them up first", "Command failed: git status"),
    ("Requested release version differs from package version", "Command failed: git fetch"),
    ("uv.lock project version disagrees with pyproject.toml", "Missing uv.lock"),
    ("file is not a database", "Command failed: git fetch"),
])
def test_013_exact_controller_cause(message: str, wrong: str) -> None:
    assert witness.rejection(_result(message), message) == message
    with pytest.raises(AssertionError, match="rejection cause"):
        witness.rejection(_result(wrong), message)


def test_013_offline_not_generic_uv_failure() -> None:
    good = _result("Command failed: uv sync")
    good.stderr = "Network connectivity is disabled, but requested data wasn't found in the cache\n" + good.stderr
    assert witness.offline_rejection(good)["offline_diagnostic"] == "network connectivity is disabled"
    bad = _result("Command failed: uv sync")
    bad.stderr = "cache I/O error\n" + bad.stderr
    with pytest.raises(AssertionError):
        witness.offline_rejection(bad)
    good.stderr = "permission denied\n" + good.stderr
    with pytest.raises(AssertionError):
        witness.offline_rejection(good)


def test_013_actual_obstruction_not_earlier_failure(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.write_text("obstruction")
    try:
        (root / SNAP).mkdir(parents=True)
    except OSError as exc:
        actual = _result(str(exc))
    else:
        pytest.fail("ineffective fixture")
    assert witness.obstruction_rejection(actual, root)["exception"] in {"NotADirectoryError", "FileExistsError", "FileNotFoundError", "PermissionError"}
    with pytest.raises(AssertionError):
        witness.obstruction_rejection(_result("Command failed: git fetch"), root)
    assert root.read_text() == "obstruction"


def test_013_schema_rejection_not_import_error() -> None:
    good = subprocess.CompletedProcess([], 1, json.dumps({"exception": "SchemaVersionMismatchError", "expected": 13, "actual": 999}), "")
    assert witness.schema_rejection(good)["actual"] == 999
    with pytest.raises(AssertionError):
        witness.schema_rejection(subprocess.CompletedProcess([], 1, "", "ImportError"))


def _sqlite(path: Path, metric: float) -> dict:
    # Real LocalDatabase, with the actual qualification fixture producer.
    # Compare material logical observations taken before any destructive test.
    with patch.dict(os.environ, {"MATRIX_TEST_DB": str(path), "MATRIX_TEST_METRIC": str(metric)}):
        exec(compile(witness.SEED_DATABASE, "<synthetic-db-seed>", "exec"), {})
    value = witness.semantic_database(path)
    witness.validate_seed(value, metric)
    assert len(value["tables"]["runs"]) == 2
    assert [row[3] for row in value["tables"]["run_metrics"]] == [metric, metric + 10]
    return value


def _semantic(path: Path) -> dict[str, object]:
    # Execute the real probe's semantic function rather than a rival implementation.
    from tools.ci import probe_personal_release_actual_windows as probe
    tree = ast.parse(Path(probe.__file__).read_text(encoding="utf-8"))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "semantic")
    ns = dict(vars(probe))
    exec(compile(ast.Module(body=[node], type_ignores=[]), probe.__file__, "exec"), ns)
    return ns["semantic"](path)


def _snapshot(path: Path) -> dict:
    path.mkdir()
    expected = {}
    with tempfile.TemporaryDirectory() as temporary:
        for name, metric in DBS.items():
            source = Path(temporary) / name
            expected[name] = _sqlite(source, metric)
            with (closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as src,
                  closing(sqlite3.connect(path / name)) as target):
                src.backup(target)
    (path / "README.txt").write_text(witness.MARKER, encoding="utf-8")
    (path / "user_settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
    return expected


def test_014_activation_identity_not_older_equivalent(tmp_path: Path) -> None:
    _snapshot(tmp_path / OLDER)
    before = witness.inventory(tmp_path)
    _snapshot(tmp_path / SNAP)
    def response(name: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, f"ACTIVE v0.2.0 {NEW} backup: {tmp_path / name}\n", "")
    assert witness.activation_snapshot(response(SNAP), tmp_path, before, "v0.2.0", NEW) == tmp_path / SNAP
    with pytest.raises(AssertionError, match="does not belong"):
        witness.activation_snapshot(response(OLDER), tmp_path, before, "v0.2.0", NEW)


@pytest.mark.parametrize("defect", ["none", "missing-marker", "missing-db", "missing-json", "invalid-db", "altered-db", "altered-settings"])
def test_014_recovery_requires_complete_semantic_snapshot(tmp_path: Path, defect: str) -> None:
    snapshot = tmp_path / SNAP
    expected = _snapshot(snapshot)
    path = snapshot / "smart_alloc_current.sqlite"
    if defect == "missing-marker":
        (snapshot / "README.txt").unlink()
    elif defect == "missing-db":
        path.unlink()
    elif defect == "missing-json":
        (snapshot / "user_settings.json").unlink()
    elif defect == "invalid-db":
        path.write_bytes(b"not SQLite")
    elif defect == "altered-db":
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE runs SET status='changed'")
            db.commit()
    elif defect == "altered-settings":
        (snapshot / "user_settings.json").write_text("{}")
    if defect == "none":
        result = witness.recover_snapshot(snapshot, tmp_path / "restored", expected, SETTINGS, _semantic)
        assert result["recovered"] == expected
    else:
        with pytest.raises((AssertionError, sqlite3.DatabaseError)):
            witness.recover_snapshot(snapshot, tmp_path / "restored", expected, SETTINGS, _semantic)


def test_017_actual_active_database_mutation_rejected(tmp_path: Path) -> None:
    expected = {}
    for name, metric in DBS.items():
        path = tmp_path / name
        expected[path] = _sqlite(path, metric)
    witness.validate_persistence(_semantic, expected)
    with closing(sqlite3.connect(tmp_path / "smart_alloc_current.sqlite")) as db:
        db.execute("UPDATE runs SET status='changed'")
        db.commit()
    assert _semantic(tmp_path / "smart_alloc_1405.sqlite") == expected[tmp_path / "smart_alloc_1405.sqlite"]
    with pytest.raises(AssertionError, match="smart_alloc_current"):
        witness.validate_persistence(_semantic, expected)


@pytest.mark.parametrize("defect", ["none", "missing", "wrong-db", "wrong-setting", "wrong-record", "wrong-source", "wrong-version", "failed-start"])
def test_017_consumer_and_rollback_witness(tmp_path: Path, defect: str) -> None:
    active = tmp_path / "smart_alloc_current.sqlite"
    annual = tmp_path / "smart_alloc_1405.sqlite"
    active.touch()
    annual.touch()
    directory = tmp_path / f"v0.1.0--{OLD[:12]}"
    directory.mkdir()
    value = _new_witnesses()["consumers"]["rollback"] | {"database": str(active), "source": str(directory)}
    report = tmp_path / "observation.json"
    changes = {"wrong-db": {"database": str(annual)}, "wrong-setting": {"setting": False},
        "wrong-record": {"metrics": [["D4.synthetic", 1.0]]}, "wrong-source": {"source": str(tmp_path)},
        "wrong-version": {"version": "0.2.0"}, "failed-start": {"exit_code": 1}}
    if defect != "missing":
        report.write_text(json.dumps(value | changes.get(defect, {})), encoding="utf-8")
    if defect == "none":
        assert witness.consume(report, directory, active, "0.1.0")["setting"] is True
    else:
        with pytest.raises(AssertionError):
            witness.consume(report, directory, active, "0.1.0")


@pytest.mark.parametrize("case,section,key", [
    ("N1", "causal_witnesses", "N1"), ("N3", "causal_witnesses", "N3-tag"),
    ("N3", "causal_witnesses", "N3-lock"), ("N4", "causal_witnesses", "N4"),
    ("N5", "causal_witnesses", "N5"), ("N6", "causal_witnesses", "N6"),
    ("N8", "causal_witnesses", "N8"), ("BASELINE", "consumers", "baseline"),
    ("UPGRADE", "consumers", "restart"), ("ROLLBACK", "consumers", "rollback"),
    ("RECOVERY", "recovery", "completion_marker"),
])
def test_new_witness_required_at_registration_and_final(tmp_path: Path, case: str, section: str, key: str) -> None:
    from tools.ci import probe_personal_release_actual_windows as probe
    evidence = _evidence()
    tree = ast.parse(Path(probe.__file__).read_text(encoding="utf-8"))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "passed")
    ns = dict(vars(probe), evidence=evidence, expected_databases=_expected_databases(), expected_native=deepcopy(NATIVE_EXPECTED))
    exec(compile(ast.Module(body=[node], type_ignores=[]), probe.__file__, "exec"), ns)
    ns["passed"](case)
    assert case in evidence["cases"]
    evidence["cases"].clear()
    del evidence[section][key]
    with pytest.raises(AssertionError):
        ns["passed"](case)
    assert case not in evidence["cases"]
    with pytest.raises(AssertionError), _record_v020_qualification(evidence, tmp_path):
        _complete(evidence)
    assert _saved(tmp_path)["conclusion"] == "FAIL"



def test_013_dirty_checkout_filesystem_identity(tmp_path: Path) -> None:
    checkout = tmp_path / "client"
    checkout.mkdir()
    alias = checkout / ".." / "client"
    other = tmp_path / "other"
    other.mkdir()
    def result(path: Path, code: int = 1) -> subprocess.CompletedProcess[str]:
        return _result(f"Local edits/untracked files in {path}; move or back them up first", code)
    assert witness.dirty_rejection(result(checkout), checkout) == "dirty checkout"
    assert witness.dirty_rejection(result(alias), checkout) == "dirty checkout"
    with pytest.raises(AssertionError, match="different checkout"):
        witness.dirty_rejection(result(other), checkout)
    with pytest.raises(AssertionError, match="cause mismatch"):
        witness.dirty_rejection(_result("Command failed: git status"), checkout)
    with pytest.raises(AssertionError, match="cause mismatch"):
        witness.dirty_rejection(result(checkout, 2), checkout)



def test_013_backup_obstruction_filesystem_identity(tmp_path: Path) -> None:
    parent = tmp_path / "client"
    parent.mkdir()
    root = parent / "backups"
    root.write_text("obstructed")
    alias = parent / ".." / "client" / "backups"
    other = parent / "other"
    other.write_text("unrelated obstruction")
    def actual(path: Path) -> subprocess.CompletedProcess[str]:
        try:
            (path / SNAP).mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            return _result(str(exc))
        raise AssertionError("Fixture must obstruct mkdir")
    assert witness.obstruction_rejection(actual(root), root)["destination"] in {"backups", SNAP}
    assert witness.obstruction_rejection(actual(alias), root)["destination"] in {"backups", SNAP}
    with pytest.raises(AssertionError, match="unrelated path"):
        witness.obstruction_rejection(actual(other), root)
    assert root.read_text() == "obstructed"


@pytest.mark.parametrize("sql", [
    "DELETE FROM runs WHERE run_uuid='d4-upgrade-synthetic'",
    "DELETE FROM runs WHERE run_uuid='d4-other-synthetic'",
    "DELETE FROM run_metrics WHERE run_id=2",
    "UPDATE qa_summary SET run_id=1 WHERE run_id=2",
    "UPDATE runs SET message='changed' WHERE id=2",
    "UPDATE run_metrics SET metric_value=999 WHERE run_id=2",
    "DELETE FROM trace_snapshots WHERE run_id=2",
    "DELETE FROM qa_snapshots WHERE run_id=2",
    "UPDATE roster_sources SET file_name='changed'",
    "DELETE FROM schools WHERE \"کد مدرسه\"=900002",
    "UPDATE groupcodes SET is_active=0 WHERE group_code=(SELECT MIN(group_code) FROM groupcodes)",
    "DELETE FROM reference_meta WHERE table_name='schools'",
    "UPDATE year_meta SET academic_year='1404'",
])
def test_019_material_mutation_rejected(tmp_path: Path, sql: str) -> None:
    path = tmp_path / "smart_alloc_1405.sqlite"
    expected = _sqlite(path, 1.0)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(sql)
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    with pytest.raises(AssertionError, match="Persisted semantic data differ"):
        witness.validate_persistence(witness.semantic_database, {path: expected})


@pytest.mark.parametrize("where", ["backup", "restored"])
def test_019_nonselected_recovery_loss(tmp_path: Path, where: str) -> None:
    snapshot = tmp_path / SNAP
    expected = _snapshot(snapshot)
    dest = tmp_path / "restored"
    def mutate(path: Path) -> None:
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("DELETE FROM runs WHERE id=2")
            db.commit()
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    name = "smart_alloc_current.sqlite"
    if where == "backup":
        mutate(snapshot / name)
    def observe(path: Path) -> dict:
        if where == "restored" and path == dest / name:
            mutate(path)
        return witness.semantic_database(path)
    with pytest.raises(AssertionError, match="semantic data differ"):
        witness.recover_snapshot(snapshot, dest, expected, SETTINGS, observe)


@pytest.mark.parametrize("mutation", ["healthy", "wrong_tree", "wrong_tag", "wrong_version", "wrong_pin",
    "wrong_candidate", "missing_scenario", "wrong_environment", "wrong_attempt", "wrong_runtime",
    "same_backup", "absent_partial", "bad_marker", "duplicate_inventory", "impossible_inventory",
    "nonselected_loss", "missing_material", "missing_native", "wrong_namespace", "wrong_preference",
    "wrong_palette", "hidden_diagnostics", "fallback_layout", "missing_stage", "seed_not_written"])
def test_rev03_final_boundary(tmp_path: Path, mutation: str) -> None:
    report = _evidence()
    _complete(report)
    if mutation == "wrong_tree":
        report["source"]["candidate_tree"] = "c" * 40
    if mutation == "wrong_tag":
        report["source"]["old_tag_object"] = "c" * 40
    if mutation == "wrong_version":
        report["source"]["candidate_version"] = "0.3.0"
    if mutation == "wrong_pin":
        report["source"]["python_pin"] = "3.12"
    if mutation == "wrong_candidate":
        wrong = "c" * 40
        report["source"]["candidate_commit"] = report["recovery"]["activation_sha"] = wrong
        report["causal_witnesses"]["N3-tag"]["source_sha"] = wrong
        for value in report["consumers"].values():
            if value["version"] == "0.2.0":
                value["source"] = f"v0.2.0--{wrong[:12]}"
    if mutation == "missing_scenario":
        del report["scenario"]
    if mutation == "wrong_environment":
        report["environment"] = "other"
    if mutation == "wrong_attempt":
        report["invocation"]["GITHUB_RUN_ATTEMPT"] = "2"
    if mutation == "wrong_runtime":
        report["runtime"]["python"] = "3.12"
    if mutation == "same_backup":
        report["causal_witnesses"]["N6"]["partial_snapshot"] = SNAP
    if mutation == "absent_partial":
        report["recovery"]["before"].remove(OLDER)
        report["recovery"]["after"].remove(OLDER)
    if mutation == "bad_marker":
        report["causal_witnesses"]["N6"]["completion_marker"] = True
    if mutation == "duplicate_inventory":
        report["recovery"]["before"].append(OLDER)
    if mutation == "impossible_inventory":
        report["recovery"]["after"].append("impossible-extra")
    if mutation == "nonselected_loss":
        report["recovery"]["recovered"]["smart_alloc_current.sqlite"]["tables"]["runs"].pop()
    if mutation == "missing_material":
        del report["consumers"]["baseline"]["material_rows"]
    if mutation == "missing_native":
        del report["consumers"]["baseline"]["native_settings"]
    if mutation == "wrong_namespace":
        report["consumers"]["candidate"]["native_settings"]["namespaces"] = ["other"]
    if mutation == "wrong_preference":
        report["consumers"]["baseline"]["native_settings"]["theme_preference"] = "light"
    if mutation == "wrong_palette":
        report["consumers"]["restart"]["native_settings"]["palette_window"] = "#edeff1"
    if mutation == "hidden_diagnostics":
        report["consumers"]["rollback"]["native_settings"]["diagnostics_visible"] = False
    if mutation == "fallback_layout":
        report["consumers"]["candidate"]["native_settings"]["diagnostics_ratio"] = 0.28
    if mutation == "missing_stage":
        del report["consumers"]["rollback"]
    if mutation == "seed_not_written":
        report["native_seed"]["layout_written"] = False
    if mutation == "healthy":
        with _record_v020_qualification(report, tmp_path):
            pass
        assert _saved(tmp_path)["conclusion"] == "PASS"
    else:
        match = ("Qualification report identity" if (mutation.startswith("wrong_")
                 and mutation not in {"wrong_namespace", "wrong_preference", "wrong_palette"}
                 or mutation == "missing_scenario") else None)
        with pytest.raises(AssertionError, match=match), _record_v020_qualification(report, tmp_path):
            pass
        assert _saved(tmp_path)["conclusion"] == "FAIL"


@pytest.mark.parametrize("primary,publication", [(False, False), (True, False), (False, True), (True, True)])
def test_020_operation_and_publication_failures(tmp_path: Path, monkeypatch, primary: bool, publication: bool) -> None:
    target = tmp_path / "two-version-upgrade.json"
    target.write_text('{"conclusion":"PASS","stale":true}')
    if publication:
        def fail(*args):
            raise PermissionError("injected replace failure")
        monkeypatch.setattr(probe.os, "replace", fail)
    evidence = {}
    def operation():
        with _record_two_version_evidence(evidence, tmp_path):
            assert not target.exists()
            if primary:
                raise ValueError("operation failure")
    if primary:
        with pytest.raises(ValueError, match="operation failure") as exc:
            operation()
        if publication:
            assert any("PermissionError" in note for note in exc.value.__notes__)
    elif publication:
        with pytest.raises(PermissionError):
            operation()
    else:
        operation()
    assert not list(tmp_path.glob("*.tmp"))
    if publication:
        assert not target.exists()
    else:
        result = _saved(tmp_path)
        assert "stale" not in result
        assert result["conclusion"] == ("FAIL" if primary else "PASS")


def test_005_fresh_invocation(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "evidence"
    dest.mkdir()
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    with pytest.raises(FileExistsError):
        probe._prepare_evidence_directory(dest)
    assert not out.exists()
    fresh = tmp_path / "fresh"
    probe._prepare_evidence_directory(fresh)
    assert fresh.is_dir() and out.read_text() == f"evidence_dir={fresh}\n"


def test_005_early_host_rejection(tmp_path: Path) -> None:
    dest = tmp_path / "never-created"
    out = tmp_path / "github-output"
    env = os.environ | {"MATRIX_UPGRADE_EVIDENCE_DIR": str(dest), "GITHUB_OUTPUT": str(out), "GITHUB_ACTIONS": "false"}
    result = subprocess.run([sys.executable, "-m", "tools.ci.probe_personal_release_actual_windows"], env=env, capture_output=True, text=True)
    assert result.returncode != 0 and "disposable Windows Actions" in result.stderr
    assert not dest.exists() and not out.exists()


def test_003_future_version_rejected(monkeypatch) -> None:
    monkeypatch.setenv("MATRIX_EXPECTED_SOURCE_SHA", "a" * 40)
    monkeypatch.setattr(probe, "select_candidate_identity", lambda root: ("0.3.0", "3.11", "v0.3.0"))
    with pytest.raises(AssertionError):
        probe.qualify_published_two_version_upgrade()


def test_019_current_year_metadata_survives_actual_open(tmp_path: Path) -> None:
    # MainWindow opens the Current DB through YearDatabaseManager.open_year.
    from app.infra.year_database_manager import YearDatabaseManager

    path = tmp_path / "smart_alloc_current.sqlite"
    baseline = _sqlite(path, 2.0)
    assert baseline["tables"]["year_meta"][0][1] == "current"
    db = YearDatabaseManager(tmp_path).open_year("current")
    db.close_all_connections()
    witness.validate_persistence(witness.semantic_database, {path: baseline})
