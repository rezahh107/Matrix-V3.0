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


# Bounded v13 synthetic history scope: all columns/rows of these populated
# tables. No changes are permitted within the populated fixture scope.
# Imported caches and externally selected files are separate; no arbitrary-data
# recovery claim. Built-in groupcodes and reference/roster metadata are included.
MATERIAL_COLUMNS = {
    "schema_meta": ("id", "schema_version", "policy_version", "ssot_version", "created_at"),
    "runs": ("id", "run_uuid", "started_at", "finished_at", "policy_version", "ssot_version",
             "entrypoint", "cli_args", "db_path", "input_files_json", "input_hashes_json",
             "total_students", "total_allocated", "total_unallocated", "history_metrics_json",
             "qa_summary_json", "status", "message"),
    "run_metrics": ("id", "run_id", "metric_key", "metric_value"),
    "qa_summary": ("id", "run_id", "violation_code", "severity", "count"),
    "trace_snapshots": ("run_id", "trace_json", "summary_json", "history_info_json"),
    "qa_snapshots": ("run_id", "qa_summary_json", "qa_details_json", "qa_extras_json"),
    "roster_sources": ("id", "source_type", "file_name", "imported_at", "academic_year"),
    "year_meta": ("id", "academic_year", "created_at"),
    "reference_meta": ("table_name", "refreshed_at", "source", "row_count", "version_tag", "source_filename", "imported_at"),
    "groupcodes": ("group_code", "level", "grade", "track", "is_active", "version_tag", "source_filename", "imported_at"),
    "schools": ("کد مدرسه", "نام مدرسه", "مرکز گلستان صدرا", "جنسیت", "فعال", "version_tag", "source_filename", "imported_at"),
}

# Executed by the released worktree's own interpreter and LocalDatabase APIs.
# The same source is used by local regression tests against candidate APIs.
SEED_DATABASE = """import os
from datetime import UTC, datetime
from pathlib import Path
from app.infra.local_database import LocalDatabase, RunRecord, RunMetricRow, QaSummaryRow
import pandas as pd
path = Path(os.environ['MATRIX_TEST_DB'])
assert not path.exists(), 'Synthetic DB fixture must be fresh'
db = LocalDatabase(path, academic_year="1405" if path.name.endswith("1405.sqlite") else "current")
db.initialize()
now = datetime(2026, 1, 1, tzinfo=UTC)
base_metric = float(os.environ['MATRIX_TEST_METRIC'])
for index, uuid in enumerate(('d4-upgrade-synthetic', 'd4-other-synthetic')):
    total = 1 + index
    rec = RunRecord(uuid, now, now, 'synthetic', 'synthetic', 'allocate',
        None, None, '{}', '{}', total, total, 0, None, None, 'success',
        f'synthetic-{base_metric}-{index}')
    rid = db.insert_run(rec)
    db.insert_run_metrics([RunMetricRow(rid, 'D4.synthetic', base_metric + 10 * index)])
    db.insert_qa_summary([QaSummaryRow(rid, 'D4.synthetic.qa', 'info', total)])
    frame = pd.DataFrame({"synthetic_value": [total], "synthetic_uuid": [uuid]})
    db.insert_trace_snapshot(run_id=rid, trace_df=frame)
    db.insert_qa_snapshot(run_id=rid, qa_summary_df=frame, qa_details_df=frame)
db.record_roster_source(source_type="students", file_name="synthetic-roster.xlsx", academic_year="1405")
db.upsert_schools(pd.DataFrame([[900001, "synthetic-school-A", 0, 1, 1, "synthetic-v1", "synthetic-schools.xlsx", "2026-01-01"],
                              [900002, "synthetic-school-B", 1, 0, 1, "synthetic-v1", "synthetic-schools.xlsx", "2026-01-01"]],
                             columns=["کد مدرسه", "نام مدرسه", "مرکز گلستان صدرا", "جنسیت", "فعال", "version_tag", "source_filename", "imported_at"]))
db.record_reference_meta(table_name="schools", source="synthetic", row_count=2,
                         version_tag="synthetic-v1", source_filename="synthetic-schools.xlsx", imported_at=now)
db.close_all_connections()
"""


def semantic_database(path: Path) -> dict[str, object]:
    """Read the complete selected logical scope; do not create or repair the DB."""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        tables = {}
        for name, columns in MATERIAL_COLUMNS.items():
            info = db.execute(f"PRAGMA table_info({name})").fetchall()
            key = columns[0]
            if tuple(row[1] for row in info) != columns:
                raise AssertionError(f"Unexpected selected schema: {name}")
            if name == "schools":
                # Public upsert_schools owns this table and creates a unique index,
                # rather than preserving the initial empty-table primary key.
                unique = db.execute("PRAGMA index_list(schools)").fetchall()
                if not any(row[1] == "idx_schools_code" and row[2] == 1 for row in unique):
                    raise AssertionError("Missing schools identity index")
                if [row[2] for row in db.execute("PRAGMA index_info(idx_schools_code)")] != [key]:
                    raise AssertionError("Wrong schools identity index")
            elif [row[1] for row in info if row[5]] != [key]:
                raise AssertionError(f"Unexpected selected primary key: {name}")
            if name in {"run_metrics", "qa_summary", "trace_snapshots", "qa_snapshots"}:
                fk = db.execute(f"PRAGMA foreign_key_list({name})").fetchall()
                if len(fk) != 1 or tuple(fk[0][2:5]) != ("runs", "run_id", "id") or fk[0][6] != "CASCADE":
                    raise AssertionError(f"Unexpected selected relationship: {name}")
            # Identifiers are fixed, internal, explicit contract constants.
            tables[name] = [list(row) for row in db.execute(f'SELECT * FROM {name} ORDER BY "{key}"')]
        meta = tables["schema_meta"]
        if len(meta) != 1 or meta[0][0] != 1:
            raise AssertionError("Unexpected schema metadata identity")
        uuids = [row[1] for row in tables["runs"]]
        if len(uuids) != len(set(uuids)) or not all(isinstance(u, str) and u for u in uuids):
            raise AssertionError("Unexpected run identity")
        integrity = db.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchall():
            raise AssertionError("Selected database integrity or foreign keys failed")
    # Preserve the previous selected-run witness for compatibility; the
    # complete material tables below, not this projection, determine equality.
    selected = [row for row in tables["runs"] if row[1] == "d4-upgrade-synthetic"]
    ids = {row[0] for row in selected}
    return {"integrity": "ok", "foreign_keys": [], "schema": meta[0][1],
            "runs": [[row[1], row[16]] for row in selected],
            "metrics": [[row[2], row[3]] for row in tables["run_metrics"] if row[1] in ids],
            "tables": tables}


def validate_seed(data: dict, base_metric: float) -> None:
    """Check baseline fixture coverage against the explicit independent seed contract."""
    if data.get("schema") != 13 or data.get("integrity") != "ok" or data.get("foreign_keys") != []:
        raise AssertionError("Invalid baseline integrity/schema")
    tables = data["tables"]
    if set(tables) != set(MATERIAL_COLUMNS) or any(len(tables[name]) != 2 for name in ("runs", "run_metrics", "qa_summary", "trace_snapshots", "qa_snapshots")):
        raise AssertionError("Incomplete representative seed data")
    if (len(tables["roster_sources"]) != 1
            or tables["roster_sources"][0][1:3] != ["students", "synthetic-roster.xlsx"]
            or tables["roster_sources"][0][4] != "1405"
            or len(tables["groupcodes"]) != 33
            or [row[:2] for row in tables["schools"]] != [[900001, "synthetic-school-A"], [900002, "synthetic-school-B"]]
            or not any(row[0] == "schools" and row[2:6] == ["synthetic", 2, "synthetic-v1", "synthetic-schools.xlsx"]
                       for row in tables["reference_meta"])
            or len(tables["year_meta"]) != 1
            or tables["year_meta"][0][1] != ("1405" if base_metric == 1.0 else "current")):
        raise AssertionError("Incomplete representative roster/reference/year fixture")
    for index, uuid in enumerate(("d4-upgrade-synthetic", "d4-other-synthetic")):
        row = tables["runs"][index]
        rid = row[0]
        frame = {"columns": ["synthetic_value", "synthetic_uuid"], "index": [0], "data": [[1 + index, uuid]]}
        traces = [r for r in tables["trace_snapshots"] if r[0] == rid]
        qa = [r for r in tables["qa_snapshots"] if r[0] == rid]
        if (len(traces) != 1 or len(qa) != 1 or json.loads(traces[0][1]) != frame
                or json.loads(qa[0][1]) != frame or json.loads(qa[0][2]) != frame):
            raise AssertionError("Representative baseline trace/QA snapshot differs from seed")
        if (row[1] != uuid or row[11:14] != [1 + index, 1 + index, 0]
                or row[16:] != ["success", f"synthetic-{base_metric}-{index}"]
                or [r[1:] for r in tables["run_metrics"] if r[1] == rid] != [[rid, "D4.synthetic", base_metric + 10 * index]]
                or [r[1:] for r in tables["qa_summary"] if r[1] == rid] != [[rid, "D4.synthetic.qa", "info", 1 + index]]):
            raise AssertionError("Representative baseline fixture differs from the seed contract")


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
    backup = {}
    for name, wanted in expected.items():
        original = snapshot / name
        backup[name] = semantic(original)
        if backup[name] != wanted:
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
            "backup": backup, "recovered": recovered, "settings": payload}


# Windows-only observation uses the real application and native QSettings.
# The probe supplies a separate expected layout ratio captured in the seeding launch.
NATIVE_NAMESPACES = ("YourOrganization/MentorAllocation", "YourOrg/AllocationApp")


def validate_native(value: dict, expected: dict, *, seed: bool = False) -> None:
    if (not isinstance(value, dict) or value.get("namespaces") != list(NATIVE_NAMESPACES)
            or value.get("native") is not True or value.get("theme_preference") != "dark"
            or value.get("theme_mode") != "dark" or value.get("palette_window") != "#191b1d"
            or value.get("diagnostics_visible") is not True
            or value.get("saved_layout") is not (not seed)
            or (seed and (value.get("layout_written") is not True
                          or value.get("fallback_ratio") != expected.get("fallback_ratio")))):
        raise AssertionError("Missing or ineffective native settings consumer observation")
    ratio = value.get("diagnostics_ratio")
    wanted = expected.get("diagnostics_ratio")
    fallback = expected.get("fallback_ratio")
    if (type(ratio) not in (int, float) or type(wanted) not in (int, float)
            or type(fallback) not in (int, float) or not 0 < ratio < 1
            or not 0 < wanted < 1 or not 0 < fallback < 1
            or abs(wanted - fallback) < 0.15 or abs(ratio - wanted) > 0.08
            or abs(ratio - fallback) < 0.10):
        raise AssertionError("Diagnostics layout is not the independently seeded nondefault layout")


# Use an actual application launch for both producing and consuming the layout.
# Do not substitute a splitter, preference reader or window.
# Loaded ONLY into the real `python -m app.main` child of the disposable CMD start.
# Observe the actual main() return frame; no replacement window or DB selection.
OBSERVER = '''import json, os, sys
from pathlib import Path
if sys.orig_argv[-2:] == ["-m", "app.main"] and os.environ.get("MATRIX_TEST_CONSUMER_REPORT"):
    native = {}
    scheduled = False
    def trace(frame, event, arg):
        global scheduled
        if (frame.f_code.co_name != "main" or
                Path(frame.f_code.co_filename).resolve() != Path.cwd() / "app" / "main.py"):
            return None
        if event == "line" and not scheduled:
            window = frame.f_locals.get("window")
            if window is not None and window.isVisible():
                from PySide6.QtCore import QTimer
                scheduled = True
                QTimer.singleShot(0, lambda: guarded(inspect_settings, window))
                sys.settrace(None)
        return trace
    def guarded(callback, *args):
        try:
            callback(*args)
        except Exception as exc:
            native.clear()
            native["failure"] = type(exc).__name__ + ": " + str(exc)
            print("Native settings witness failed: " + native["failure"], file=sys.stderr)
    def inspect_settings(window):
        from PySide6.QtCore import QByteArray, QSettings, QTimer
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QApplication
        explicit = QSettings("YourOrganization", "MentorAllocation")
        implicit = QSettings()
        def namespace(settings, org, app):
            expected = ("HKEY_CURRENT_USER/Software/" + org + "/" + app).casefold()
            return (settings.format() == QSettings.Format.NativeFormat
                    and settings.scope() == QSettings.Scope.UserScope
                    and settings.fileName().replace(chr(92), "/").lstrip("/").casefold() == expected)
        assert namespace(explicit, "YourOrganization", "MentorAllocation")
        assert namespace(implicit, "YourOrg", "AllocationApp")
        implicit.setFallbacksEnabled(False)
        explicit.setFallbacksEnabled(False)
        assert explicit.value("ui/theme") == "dark"
        seed = os.environ.get("MATRIX_TEST_LAYOUT_SEED") == "1"
        window.resize(1440, 1200)  # Same disposable viewport for every observation.
        saved = implicit.value("ui/main_splitter_v2")
        assert not window.diagnostics_expanded()
        assert window._diagnostics_toggle is not None
        window._diagnostics_toggle.click()
        def ratio():
            sizes = window._splitter.sizes()
            assert len(sizes) == 2 and min(sizes) > 0
            assert window._diagnostics_pane.isVisible() and window.diagnostics_expanded()
            return sizes[1] / sum(sizes)
        def capture():
            if seed:
                assert saved is None
                fallback = ratio()
                total = sum(window._splitter.sizes())
                window._splitter.setSizes([round(total * 0.45), round(total * 0.55)])
                QTimer.singleShot(100, lambda: guarded(finish, fallback))
            else:
                assert isinstance(saved, QByteArray) and not saved.isEmpty()
                finish(None)
        def finish(fallback):
            native.update({"namespaces": ["YourOrganization/MentorAllocation", "YourOrg/AllocationApp"],
                "native": True, "theme_preference": window._prefs.theme,
                "theme_mode": window._theme.mode,
                "palette_window": QApplication.instance().palette().color(QPalette.ColorRole.Window).name(),
                "diagnostics_visible": window._diagnostics_pane.isVisible(),
                "diagnostics_ratio": ratio(), "saved_layout": not seed})
            if seed:
                native["fallback_ratio"] = fallback
                # The genuine application collapse action persists the layout.
                window._diagnostics_toggle.click()
                implicit.sync()
                saved_after = implicit.value("ui/main_splitter_v2")
                assert isinstance(saved_after, QByteArray) and not saved_after.isEmpty()
                assert implicit.status() == QSettings.Status.NoError
                native["layout_written"] = True
        QTimer.singleShot(100, lambda: guarded(capture))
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
        all_runs = sorted(db.fetch_runs(), key=lambda value: value["id"])
        material_rows = {"runs": [list(r) for r in all_runs],
            "run_metrics": [list(m) for m in sorted(
                (m for r in all_runs for m in db.fetch_metrics_for_run(r["id"])),
                key=lambda value: value["id"])],
            "qa_summary": [list(q) for q in sorted(
                (q for r in all_runs for q in db.fetch_qa_summary(r["id"])),
                key=lambda value: value["id"])]}
        witness = {"database": str(db.path.resolve()), "source": str(Path.cwd().resolve()),
                   "version": frame.f_globals["__version__"], "exit_code": result,
                   "schema": db.get_schema_version(), "run": [row["run_uuid"], row["status"]],
                   "metrics": [[m["metric_key"], m["metric_value"]] for m in metrics],
                   "setting": window._user_settings.enable_history_metrics,
                   "consumer": type(window).__module__, "material_rows": material_rows,
                   "native_settings": native}
        db.close_all_connections()
        Path(os.environ["MATRIX_TEST_CONSUMER_REPORT"]).write_text(json.dumps(witness), encoding="utf-8")
    sys.setprofile(observe)
    sys.settrace(trace)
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



def validate_material_case(case: str, evidence: dict, expected: dict[str, dict]) -> None:
    """Validate selected data against baseline observations kept outside the report."""
    if case not in STAGES and case not in {"PERSISTED_BASELINE", "RECOVERY"}:
        return
    if set(expected) != DB_NAMES:
        raise AssertionError("Missing independent semantic baseline")
    for name, value in expected.items():
        validate_seed(value, 2.0 if name == "smart_alloc_current.sqlite" else 1.0)
    if evidence.get("semantic_expected") != expected:
        raise AssertionError("Report semantic baseline differs from independent observation")
    stages = STAGES.get(case, ()) if case != "PERSISTED_BASELINE" else ("baseline",)
    current = expected["smart_alloc_current.sqlite"]["tables"]
    for stage in stages:
        actual = evidence.get("semantic_stages", {}).get(stage)
        consumer = evidence.get("consumers", {}).get(stage, {})
        if actual != expected or consumer.get("material_rows") != {k: current[k] for k in ("runs", "run_metrics", "qa_summary")}:
            raise AssertionError(f"Incomplete or changed material data at {stage}")
    if case == "RECOVERY":
        value = evidence.get("recovery", {})
        if value.get("backup") != expected or value.get("recovered") != expected:
            raise AssertionError("Completed backup or recovered data differs from baseline")


def validate_backup_consistency(evidence: dict) -> None:
    """Cross-case N6/RECOVERY relation at the final qualification boundary."""
    partial = evidence.get("causal_witnesses", {}).get("N6", {})
    complete = evidence.get("recovery", {})
    before, after = complete.get("before"), complete.get("after")
    failed, recovered = partial.get("partial_snapshot"), complete.get("snapshot")
    inventory_name = re.compile(r"\d{8}T\d{12}Z_(?:initial_to_v0\.1\.0|v0\.1\.0_to_v0\.2\.0)\Z")
    for values in (before, after):
        if (not isinstance(values, list) or not all(isinstance(v, str) and inventory_name.fullmatch(v) for v in values)
                or len(set(values)) != len(values)):
            raise AssertionError("Malformed backup inventory")
    if (not isinstance(failed, str) or not isinstance(recovered, str) or failed == recovered
            or failed not in before or failed not in after or recovered in before
            or set(after) != set(before) | {recovered}
            or partial.get("completion_marker") is not False or complete.get("completion_marker") is not True):
        raise AssertionError("Contradictory partial/completed backup evidence")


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
