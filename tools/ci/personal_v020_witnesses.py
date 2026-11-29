"""Bounded witnesses for the existing v0.2.0 two-version qualification only."""
from __future__ import annotations

import ast
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from subprocess import CompletedProcess

# Actual controller/validator contracts, not generic failure messages.
CAUSES = {
    "N1": "dirty checkout",
    "N3-tag": "Requested release version differs from package version",
    "N3-lock": "uv.lock project version disagrees with pyproject.toml",
    "N4": "offline dependency cache miss",
    "N5": "obstructed snapshot destination",
    "N6": "file is not a database",
    "N8": "SchemaVersionMismatchError",
}
STAGES = {"BASELINE": ("baseline",), "UPGRADE": ("candidate", "restart"),
          "PERSISTENCE": ("baseline", "candidate", "restart"), "ROLLBACK": ("rollback",)}
SNAPSHOT_NAME = re.compile(r"\d{8}T\d{12}Z_v0\.1\.0_to_v0\.2\.0\Z")
MARKER = ("Pre-activation copy of ~/.smart_alloc/years SQLite and user_settings.json.\n"
          "QSettings/other externally selected files are NOT included. No automatic data restore.\n")
DB_NAMES = {"smart_alloc_current.sqlite", "smart_alloc_1405.sqlite"}


def rejection(result: CompletedProcess[str], expected: str) -> str:
    failures = [line.removeprefix("PERSONAL RELEASE FAILED: ") for line in
                result.stderr.splitlines() if line.startswith("PERSONAL RELEASE FAILED: ")]
    if result.returncode != 1 or failures != [expected]:
        raise AssertionError("Unexpected personal-release rejection cause")
    return failures[0]


def _same_existing_path(observed: Path, expected: Path) -> bool:
    try:
        return observed.is_absolute() and observed.samefile(expected)
    except OSError:
        return False


def dirty_rejection(result: CompletedProcess[str], checkout: Path) -> str:
    """Verify the exact dirty-checkout reason using filesystem identity, not path spelling."""
    prefix = "Local edits/untracked files in "
    suffix = "; move or back them up first"
    failures = [line.removeprefix("PERSONAL RELEASE FAILED: ") for line in
                result.stderr.splitlines() if line.startswith("PERSONAL RELEASE FAILED: ")]
    shape = (len(failures) == 1 and failures[0].startswith(prefix)
             and failures[0].endswith(suffix))
    if result.returncode != 1 or not shape:
        raise AssertionError(f"Dirty checkout cause mismatch: exit={result.returncode}, "
                             f"messages={len(failures)}, dirty_shape={shape}")
    reported_path = Path(failures[0][len(prefix):-len(suffix)])
    if not _same_existing_path(reported_path, checkout):
        raise AssertionError("Dirty checkout diagnostic identified a different checkout")
    return "dirty checkout"


def offline_rejection(result: CompletedProcess[str]) -> dict[str, str]:
    rejection(result, "Command failed: uv sync")
    # uv's cache-miss diagnostic must identify BOTH absence in cache and disabled
    # networking. I/O failures, missing lockfile, or arbitrary uv errors don't count.
    text = " ".join(result.stderr.lower().split())
    cache = re.search(r"(?:(?:not|wasn't) (?:found|available|present) in (?:the )?cache|cache miss|not cached)", text)
    offline = re.search(r"(?:network(?:ing| access| connectivity)? (?:is |has been )?disabled|offline mode|--offline)", text)
    if cache is None or offline is None:
        raise AssertionError("uv failure lacks offline dependency cache-miss evidence")
    if re.search(r"(?:i/o error|permission denied|access is denied|failed to (?:write|create|read) (?:the )?cache)", text):
        raise AssertionError("uv failure contains an unrelated I/O diagnostic")
    return {"cache_diagnostic": cache.group(), "offline_diagnostic": offline.group()}


def obstruction_rejection(result: CompletedProcess[str], root: Path) -> dict[str, object]:
    """Compare the actual exception to this host's mkdir failure at the fixture."""
    probe = root / "20000101T000000000000Z_v0.1.0_to_v0.2.0"
    try:
        probe.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        error_number = exc.errno
        winerror = getattr(exc, "winerror", None)
        error_type = type(exc).__name__
        # The errno/WinError and strerror are host-specific. Match the full
        # diagnostic prefix; allow only the obstructed root or a snapshot child.
        filename = exc.filename
        assert filename is not None
        expected_head = str(exc).removesuffix(repr(filename))
        assert expected_head != str(exc)
    else:
        raise AssertionError("Backup obstruction fixture was ineffective")
    failures = [line.removeprefix("PERSONAL RELEASE FAILED: ") for line in
                result.stderr.splitlines() if line.startswith("PERSONAL RELEASE FAILED: ")]
    if result.returncode != 1 or len(failures) != 1 or not failures[0].startswith(expected_head):
        raise AssertionError("Activation did not fail at the obstructed backup destination")
    observed = Path(ast.literal_eval(failures[0][len(expected_head):]))
    root_matches = _same_existing_path(observed, root)
    child_matches = (SNAPSHOT_NAME.fullmatch(observed.name) is not None
                     and _same_existing_path(observed.parent, root))
    if not root.is_file() or not (root_matches or child_matches):
        raise AssertionError("Backup error identified an unrelated path")
    return {"errno": error_number, "winerror": winerror, "exception": error_type,
            "destination": "backups" if root_matches else observed.name}


def schema_rejection(result: CompletedProcess[str]) -> dict[str, object]:
    expected = {"exception": "SchemaVersionMismatchError", "expected": 13, "actual": 999}
    if result.returncode != 1:
        raise AssertionError("Incompatible-schema initialization did not reject")
    try:
        observed = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError("Missing incompatible-schema exception witness") from exc
    if observed != expected:
        raise AssertionError("Wrong incompatible-schema rejection cause")
    return observed


def validate_persistence(semantic: Callable[[Path], dict], expected: dict[Path, dict]) -> None:
    for path, data in expected.items():
        if semantic(path) != data:
            raise AssertionError(f"Persisted semantic data differ: {path.name}")


def inventory(root: Path) -> set[str]:
    return {p.name for p in root.iterdir()}


def activation_snapshot(result: CompletedProcess[str], root: Path, before: set[str],
                        tag: str, sha: str) -> Path:
    prefix = f"ACTIVE {tag} {sha} backup: "
    lines = [line.removeprefix(prefix) for line in result.stdout.splitlines() if line.startswith(prefix)]
    if result.returncode != 0 or len(lines) != 1:
        raise AssertionError("Successful activation has no unique backup identity")
    path = Path(lines[0])
    after = inventory(root)
    if (path.parent.resolve() != root.resolve() or not path.is_dir() or path.is_symlink()
            or not SNAPSHOT_NAME.fullmatch(path.name) or path.name in before
            or after - before != {path.name} or not before <= after):
        raise AssertionError("Backup does not belong to this successful activation")
    return path


def recover_snapshot(snapshot: Path, destination: Path, expected: dict[str, dict],
                     settings: dict, semantic: Callable[[Path], dict]) -> dict:
    files = inventory(snapshot)
    if (set(expected) != DB_NAMES or files != DB_NAMES | {"user_settings.json", "README.txt"}
            or any(p.is_symlink() or not p.is_file() for p in snapshot.iterdir())
            or (snapshot / "README.txt").read_text(encoding="utf-8") != MARKER):
        raise AssertionError("Incomplete or unexpected activation backup")
    destination.mkdir(exist_ok=False)
    recovered = {}
    for name, wanted in expected.items():
        original = snapshot / name
        if semantic(original) != wanted:
            raise AssertionError("Backup semantic data differ")
        with (closing(sqlite3.connect(f"{original.resolve().as_uri()}?mode=ro", uri=True)) as src,
              closing(sqlite3.connect(destination / name)) as dest):
            src.backup(dest)
        value = semantic(destination / name)
        if value != wanted:
            raise AssertionError("Recovered semantic data differ")
        recovered[name] = value
    payload = json.loads((snapshot / "user_settings.json").read_text(encoding="utf-8"))
    if payload != settings:
        raise AssertionError("Backup settings differ")
    (destination / "user_settings.json").write_text(json.dumps(payload), encoding="utf-8")
    assert json.loads((destination / "user_settings.json").read_text(encoding="utf-8")) == settings
    return {"snapshot": snapshot.name, "files": sorted(files), "completion_marker": True,
            "recovered": recovered, "settings": payload}


# Loaded ONLY into the real `python -m app.main` child of the disposable CMD start.
# Observe the actual main() return frame; no replacement window or DB selection.
OBSERVER = '''import json, os, sys
from pathlib import Path
if sys.orig_argv[-2:] == ["-m", "app.main"] and os.environ.get("MATRIX_TEST_CONSUMER_REPORT"):
    def observe(frame, event, result):
        if (event != "return" or frame.f_code.co_name != "main"
                or Path(frame.f_code.co_filename).resolve() != Path.cwd() / "app" / "main.py"):
            return
        sys.setprofile(None)
        window = frame.f_locals.get("window")
        if result != 0 or window is None:
            return
        db = window._local_db
        row = db.fetch_run_by_uuid("d4-upgrade-synthetic")
        if row is None:
            return
        metrics = db.fetch_metrics_for_run(row["id"])
        witness = {"database": str(db.path.resolve()), "source": str(Path.cwd().resolve()),
                   "version": frame.f_globals["__version__"], "exit_code": result,
                   "schema": db.get_schema_version(), "run": [row["run_uuid"], row["status"]],
                   "metrics": [[m["metric_key"], m["metric_value"]] for m in metrics],
                   "setting": window._user_settings.enable_history_metrics,
                   "consumer": type(window).__module__}
        db.close_all_connections()
        Path(os.environ["MATRIX_TEST_CONSUMER_REPORT"]).write_text(json.dumps(witness), encoding="utf-8")
    sys.setprofile(observe)
'''


def consume(report: Path, worktree: Path, database: Path, version: str) -> dict:
    if not report.is_file():
        raise AssertionError("Actual app.main consumer observation missing")
    value = json.loads(report.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not all(isinstance(value.get(k), str) for k in ("database", "source")):
        raise AssertionError("Malformed actual consumer observation")
    if (not Path(value["database"]).samefile(database)
            or not Path(value["source"]).samefile(worktree) or value["version"] != version):
        raise AssertionError("Application consumed the wrong database/source/version")
    value["database"] = database.name
    value["source"] = worktree.name
    validate_consumer(value, version)
    return value


def validate_consumer(value: dict, version: str) -> None:
    if (not isinstance(value, dict) or value.get("database") != "smart_alloc_current.sqlite" or value.get("version") != version
            or value.get("consumer") != "app.ui.main_window" or type(value.get("exit_code")) is not int
            or value.get("exit_code") != 0
            or value.get("schema") != 13 or value.get("run") != ["d4-upgrade-synthetic", "success"]
            or value.get("metrics") != [["D4.synthetic", 2.0]] or value.get("setting") is not True):
        raise AssertionError("Ineffective database/settings/startup consumer evidence")


def validate_case_witness(case: str, evidence: dict) -> None:
    """Case acceptance and final post-cleanup validation share this predicate."""
    causal = evidence.get("causal_witnesses", {})
    variants = {"N1": ("N1",), "N3": ("N3-tag", "N3-lock"), "N4": ("N4",),
                "N5": ("N5",), "N6": ("N6",), "N8": ("N8",)}
    for variant in variants.get(case, ()):
        value = causal.get(variant, {})
        if (not isinstance(value, dict) or value.get("cause") != CAUSES[variant]
                or type(value.get("exit_code")) is not int or value.get("exit_code") != 1
                or value.get("active_state_unchanged") is not True
                or value.get("persisted_data_unchanged") is not True):
            raise AssertionError(f"Missing or invalid {variant} causal witness")
        validate_cause_facts(variant, value, evidence)
    for stage in STAGES.get(case, ()):
        value = evidence.get("consumers", {}).get(stage, {})
        version = "0.1.0" if stage in {"baseline", "rollback"} else "0.2.0"
        validate_consumer(value, version)
        source = evidence.get("source", {})
        sha = source.get("old_commit" if version == "0.1.0" else "candidate_commit")
        if not isinstance(sha, str) or value.get("source") != f"v{version}--{sha[:12]}":
            raise AssertionError("Consumer worktree identity differs from qualified source")
    if case == "RECOVERY":
        value = evidence.get("recovery", {})
        before, after = value.get("before", []), value.get("after", [])
        snapshot = value.get("snapshot", "")
        if (not isinstance(snapshot, str) or not SNAPSHOT_NAME.fullmatch(snapshot)
                or snapshot in before or set(after) - set(before) != {snapshot}
                or not set(before) <= set(after) or value.get("completion_marker") is not True
                or set(value.get("files", [])) != DB_NAMES | {"README.txt", "user_settings.json"}
                or value.get("settings", {}).get("enable_history_metrics") is not True
                or set(value.get("recovered", {})) != DB_NAMES
                or value.get("old_tag") != "v0.1.0" or value.get("new_tag") != "v0.2.0"
                or not value.get("activation_sha")
                or value.get("activation_sha") != evidence.get("source", {}).get("candidate_commit")):
            raise AssertionError("Invalid operation-bound backup recovery evidence")
        for name, data in value["recovered"].items():
            metric = 2.0 if name == "smart_alloc_current.sqlite" else 1.0
            # JSON readback uses lists; the live semantic function returns tuples.
            if (data.get("integrity") != "ok" or data.get("foreign_keys") != []
                    or data.get("schema") != 13
                    or json.loads(json.dumps(data.get("runs"))) != [["d4-upgrade-synthetic", "success"]]
                    or json.loads(json.dumps(data.get("metrics"))) != [["D4.synthetic", metric]]):
                raise AssertionError("Invalid recovered semantic evidence")



def validate_cause_facts(variant: str, value: dict, evidence: dict) -> None:
    """Reject missing/contradictory operation-specific sanitized observations."""
    source = evidence.get("source", {})
    if variant == "N1":
        valid = (value.get("dirty_status") == "M README.md"
                 and isinstance(value.get("local_edit_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", value["local_edit_sha256"]))
    elif variant == "N3-tag":
        valid = (value.get("tag") == "v0.2.1" and value.get("source_version") == "0.2.0"
                 and value.get("source_sha") == source.get("candidate_commit") and value.get("source_sha"))
    elif variant == "N3-lock":
        valid = (value.get("tag") == "v0.2.2" and value.get("source_version") == "0.2.2"
                 and value.get("lock_version") == "0.2.0" and isinstance(value.get("source_sha"), str)
                 and re.fullmatch(r"[0-9a-f]{40}", value["source_sha"])
                 and value.get("source_sha") != source.get("candidate_commit"))
    elif variant == "N4":
        valid = (value.get("offline") is True and value.get("cache_empty_before") is True
                 and isinstance(value.get("cache_diagnostic"), str)
                 and isinstance(value.get("offline_diagnostic"), str))
        if valid:
            # Reapply the same diagnostic discriminator to the sanitized actual fragments.
            offline_rejection(CompletedProcess([], 1, "", value["offline_diagnostic"] + " "
                + value["cache_diagnostic"] + "\nPERSONAL RELEASE FAILED: Command failed: uv sync"))
    elif variant == "N5":
        destination = value.get("destination", "")
        valid = (isinstance(destination, str) and (destination == "backups" or SNAPSHOT_NAME.fullmatch(destination))
                 and type(value.get("errno")) is int and value.get("exception") in
                 {"FileExistsError", "NotADirectoryError", "FileNotFoundError", "PermissionError"})
    elif variant == "N6":
        valid = (isinstance(value.get("partial_snapshot"), str) and SNAPSHOT_NAME.fullmatch(value["partial_snapshot"])
                 and value.get("completion_marker") is False and isinstance(value.get("corrupt_source_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", value["corrupt_source_sha256"]))
    else:  # N8, actual exception identity and both schema versions.
        valid = (value.get("exception") == "SchemaVersionMismatchError"
                 and value.get("expected") == 13 and value.get("actual") == 999)
    if not valid:
        raise AssertionError(f"Invalid {variant} operation-specific facts")
