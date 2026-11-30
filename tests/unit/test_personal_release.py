"""Synthetic annotated-tag upgrade/rollback; only disposable local Git repositories."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tools import personal_release as release
from tools.ci.probe_personal_release_actual_windows import select_candidate_identity
from tools.ci.qualify_uv_source import validate_version_identity


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True, stderr=subprocess.DEVNULL).strip()


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    _git(seed, "config", "user.email", "synthetic@example.invalid")
    _git(seed, "config", "user.name", "Synthetic Test")
    _write(seed, ".gitignore", ".matrix-personal/\n.venv/\n__pycache__/\n*.pyc\n")
    _write(seed, ".python-version", "3.11\n")
    _write(seed, "app/__init__.py", "")
    _write(seed, "app/main.py", "VERSION = 1\n")
    _write(seed, "config/policy.json", '{"synthetic":true}\n')
    _write(seed, "CHANGELOG.md", "## [Unreleased]\n## [1.0.0] - 2026-11-05\n")
    for version in ("1.0.0", "1.1.0"):
        _write(seed, "pyproject.toml", '[project]\nname="smart-student-allocation"\n'
               f'version="{version}"\nrequires-python=">=3.11"\n')
        _write(seed, "uv.lock", 'version = 1\nrequires-python = ">=3.11"\n'
               '[[package]]\nname = "smart-student-allocation"\n'
               f'version = "{version}"\nsource = {{ virtual = "." }}\n')
        _git(seed, "add", ".")
        _git(seed, "commit", "-m", f"fixture {version}")
        _git(seed, "tag", "-a", f"v{version}", "-m", "synthetic approved version")
        if version == "1.0.0":
            _write(seed, "app/main.py", "VERSION = 2\n")
            _write(seed, "CHANGELOG.md", "## [Unreleased]\n"
                   "## [1.1.0] - 2026-11-05\n## [1.0.0] - 2026-11-05\n")
    _git(seed, "tag", "v9.0.0")  # invalid lightweight tag, not a release
    remote = tmp_path / "remote.git"
    _git(tmp_path, "clone", "--bare", str(seed), str(remote))
    client = tmp_path / "client"
    _git(tmp_path, "clone", str(remote), str(client))
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    database = fake_home / ".smart_alloc" / "years" / "smart_alloc_1405.sqlite"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE personal (value TEXT)")
        conn.execute("INSERT INTO personal VALUES ('synthetic-kept')")
    (fake_home / ".smart_alloc" / "user_settings.json").write_text(
        '{"synthetic":"kept"}', encoding="utf-8"
    )
    return client


@pytest.fixture
def fake_uv(monkeypatch: pytest.MonkeyPatch):
    real_command = release.command
    events: list[tuple[str, str]] = []
    fail_sync = {"value": False}

    def execute(argv: list[str], *, cwd: Path, capture: bool = True) -> str:
        if argv[0] != "uv":
            return real_command(argv, cwd=cwd, capture=capture)
        events.append((" ".join(argv[:2]), cwd.name))
        if argv[1] == "sync":
            if fail_sync["value"]:
                raise release.ReleaseError("Synthetic uv sync error")
            (cwd / ".venv").mkdir(exist_ok=True)
        if argv[1] == "run":
            assert (cwd / ".venv").is_dir()
            assert (cwd / "app" / "main.py").is_file()
        return ""

    monkeypatch.setattr(release, "command", execute)
    return events, fail_sync


def _state(client: Path) -> dict:
    return json.loads((client / ".matrix-personal" / "state.json").read_text(encoding="utf-8"))


def test_selected_upgrade_rollback_and_preserved_data(checkout: Path, fake_uv) -> None:
    events, _ = fake_uv
    release.activate(checkout, "v1.0.0")
    v1 = _state(checkout)["current"]
    assert v1["tag"] == "v1.0.0"
    release.activate(checkout, "v1.1.0")
    assert _state(checkout)["current"]["tag"] == "v1.1.0"
    assert _state(checkout)["previous"] == v1
    assert (checkout / ".matrix-personal" / "versions" /
            f"v1.0.0--{v1['sha'][:12]}" / "app" / "main.py").read_text() == "VERSION = 1\n"
    release.rollback(checkout)
    assert _state(checkout)["current"] == v1
    assert _state(checkout)["previous"] is None
    assert (Path.home() / ".smart_alloc" / "user_settings.json").read_text() == '{"synthetic":"kept"}'
    with sqlite3.connect(Path.home() / ".smart_alloc" / "years" /
                         "smart_alloc_1405.sqlite") as conn:
        assert conn.execute("SELECT value FROM personal").fetchone()[0] == "synthetic-kept"
    assert any(e[0] == "uv sync" for e in events)
    backups = list((checkout / ".matrix-personal" / "backups").iterdir())
    assert len(backups) == 2
    for directory in backups:
        with sqlite3.connect(directory / "smart_alloc_1405.sqlite") as conn:
            assert conn.execute("SELECT value FROM personal").fetchone()[0] == "synthetic-kept"
        assert (directory / "user_settings.json").read_text() == '{"synthetic":"kept"}'


def test_dirty_worktree_blocks_activation_without_data_loss(checkout: Path, fake_uv) -> None:
    release.activate(checkout, "v1.0.0")
    current = _state(checkout)["current"]
    target = release.record_dir(checkout, current)
    (target / "config" / "policy.json").write_text('{"owner-edit":"keep"}')
    with pytest.raises(release.ReleaseError, match="Local edits"):
        release.activate(checkout, "v1.1.0")
    assert _state(checkout)["current"] == current
    assert (target / "config" / "policy.json").read_text() == '{"owner-edit":"keep"}'


def test_untracked_private_file_blocks_activation(checkout: Path, fake_uv) -> None:
    (checkout / "private_sabt_profile.xlsx").write_text("synthetic")
    with pytest.raises(release.ReleaseError, match="untracked"):
        release.activate(checkout, "v1.0.0")
    assert not (checkout / ".matrix-personal" / "state.json").exists()


def test_sync_failure_retains_old_version(checkout: Path, fake_uv) -> None:
    _, fail = fake_uv
    release.activate(checkout, "v1.0.0")
    before = _state(checkout)
    fail["value"] = True
    with pytest.raises(release.ReleaseError, match="Synthetic uv sync error"):
        release.activate(checkout, "v1.1.0")
    assert _state(checkout) == before
    fail["value"] = False
    release.activate(checkout, "v1.1.0")
    assert _state(checkout)["previous"] == before["current"]


def test_broken_sqlite_backup_does_not_activate_new_version(checkout: Path, fake_uv) -> None:
    release.activate(checkout, "v1.0.0")
    original = _state(checkout)
    invalid = Path.home() / ".smart_alloc" / "years" / "broken.sqlite"
    invalid.write_bytes(b"not a valid SQLite database")
    with pytest.raises(sqlite3.DatabaseError):
        release.activate(checkout, "v1.1.0")
    assert _state(checkout) == original
    assert invalid.read_bytes() == b"not a valid SQLite database"


def test_invalid_unqualified_version_and_missing_rollback(checkout: Path, fake_uv) -> None:
    for tag in ("main", "v1.1.1", "v9.0.0", "../../v1.0.0"):
        with pytest.raises(release.ReleaseError):
            release.activate(checkout, tag)
    assert not (checkout / ".matrix-personal" / "state.json").exists()
    with pytest.raises(release.ReleaseError, match="No previous"):
        release.rollback(checkout)


def test_reentrant_operation_guard_refuses_parallel_updates(checkout: Path, fake_uv) -> None:
    """A second invocation cannot read old state and concurrently overwrite it."""
    with release.operation_guard(checkout):
        with pytest.raises(release.ReleaseError, match="Another Matrix operation"):
            release.activate(checkout, "v1.0.0")
        with pytest.raises(release.ReleaseError, match="Another Matrix operation"):
            release.rollback(checkout)
        assert not (checkout / ".matrix-personal" / "state.json").exists()
    assert not (checkout / ".matrix-personal" / ".operation-lock").exists()
    release.activate(checkout, "v1.0.0")
    assert _state(checkout)["current"]["tag"] == "v1.0.0"


def test_stale_lock_fails_closed_without_deletion(checkout: Path, fake_uv) -> None:
    marker = checkout / ".matrix-personal" / ".operation-lock"
    marker.mkdir(parents=True)
    with pytest.raises(release.ReleaseError, match="stale operation lock"):
        release.activate(checkout, "v1.0.0")
    assert marker.is_dir()
    assert not (checkout / ".matrix-personal" / "state.json").exists()

def test_dirty_initial_checkout_blocks_git_write(checkout: Path, fake_uv) -> None:
    (checkout / "config" / "policy.json").write_text('{"changed":true}')
    with pytest.raises(release.ReleaseError, match="Local edits"):
        release.activate(checkout, "v1.0.0")
    assert not (checkout / ".matrix-personal").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows Git+uv integration")
def test_real_windows_uv_upgrade_rollback(checkout: Path) -> None:
    """Exercise actual Git fetch, uv Python setup, uv locked sync and import on Windows."""
    release.activate(checkout, "v1.0.0")
    initial = _state(checkout)["current"]
    assert (release.record_dir(checkout, initial) / ".venv").is_dir()
    release.activate(checkout, "v1.1.0")
    second = _state(checkout)["current"]
    assert second["tag"] == "v1.1.0" and second["sha"] != initial["sha"]
    assert (release.record_dir(checkout, second) / ".venv").is_dir()
    release.rollback(checkout)
    assert _state(checkout)["current"] == initial
    assert (release.record_dir(checkout, initial) / ".venv").is_dir()
    assert (release.record_dir(checkout, initial) / "app/main.py").read_text() == "VERSION = 1\n"


@pytest.mark.parametrize("malformed", [{}, [], False, 0, ""])
def test_read_state_rejects_falsy_current_records(tmp_path: Path, malformed) -> None:
    """Only explicit JSON null can mean no installed release."""
    path = tmp_path / "state.json"
    payload = {"current": malformed, "previous": None}
    original = json.dumps(payload).encode("utf-8")
    path.write_bytes(original)
    with pytest.raises(release.ReleaseError, match="Invalid installed release record"):
        release.read_state(path)
    assert path.read_bytes() == original


@pytest.mark.parametrize("malformed", [{}, [], False, 0, "", {"tag": "v1.0.0"},
                                       {"tag": "v1.0.0", "sha": "bad", "version": "1.0.0", "python": "3.11"},
                                       {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": []}])
def test_read_state_rejects_malformed_previous(tmp_path: Path, malformed) -> None:
    path = tmp_path / "state.json"
    current = {"tag": "v1.1.0", "sha": "b" * 40, "version": "1.1.0", "python": "3.11"}
    path.write_text(json.dumps({"current": current, "previous": malformed}), encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="Invalid installed"):
        release.read_state(path)


@pytest.mark.parametrize("record", [
    {"tag": "v1.0.0", "sha": "a" * 40, "version": "9.0.0", "python": "3.11"},
    {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": "anything"},
    {"tag": "v01.0.0", "sha": "a" * 40, "version": "01.0.0", "python": "3.11"},
    {"tag": "v1.0.0", "sha": "A" * 40, "version": "1.0.0", "python": "3.11"},
    {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": "3.11", "extra": 1},
])
def test_read_state_rejects_invalid_record_fields(tmp_path: Path, record) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"current": record, "previous": None}), encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="Invalid installed"):
        release.read_state(path)


def test_read_state_rejects_previous_without_current(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    previous = {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": "3.11"}
    path.write_text(json.dumps({"current": None, "previous": previous}), encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="Previous.*current"):
        release.read_state(path)


@pytest.mark.parametrize("same_field", ["tag", "sha"])
def test_read_state_rejects_indistinguishable_releases(tmp_path: Path, same_field: str) -> None:
    path = tmp_path / "state.json"
    current = {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": "3.11"}
    previous = {"tag": "v1.1.0", "sha": "b" * 40, "version": "1.1.0", "python": "3.11"}
    if same_field == "tag":
        previous["tag"] = current["tag"]
        previous["version"] = current["version"]
    else:
        previous["sha"] = current["sha"]
    path.write_text(json.dumps({"current": current, "previous": previous}), encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="distinct"):
        release.read_state(path)


def test_read_state_accepts_only_supported_state_relations(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    current = {"tag": "v1.1.0", "sha": "b" * 40, "version": "1.1.0", "python": "3.11.8"}
    previous = {"tag": "v1.0.0", "sha": "a" * 40, "version": "1.0.0", "python": "3.11"}
    assert release.read_state(path) == {"current": None, "previous": None}
    for state in ({"current": None, "previous": None},
                  {"current": current, "previous": None},
                  {"current": current, "previous": previous},
                  {"current": previous, "previous": current}):
        path.write_text(json.dumps(state), encoding="utf-8")
        assert release.read_state(path) == state


@pytest.mark.parametrize("malformed_target", ["current", "previous"])
def test_malformed_state_blocks_activation_without_mutations(
    checkout: Path, fake_uv, malformed_target: str
) -> None:
    events, _ = fake_uv
    release.activate(checkout, "v1.0.0")
    initial = _state(checkout)
    corrupted = {**initial, malformed_target: {}}
    state_path = checkout / ".matrix-personal" / "state.json"
    raw = (json.dumps(corrupted, sort_keys=True) + "\n").encode()
    state_path.write_bytes(raw)
    db = Path.home() / ".smart_alloc" / "years" / "smart_alloc_1405.sqlite"
    settings = Path.home() / ".smart_alloc" / "user_settings.json"
    db_bytes, settings_bytes = db.read_bytes(), settings.read_bytes()
    before_versions = sorted(x.name for x in (checkout / ".matrix-personal" / "versions").iterdir())
    before_backups = sorted(x.name for x in (checkout / ".matrix-personal" / "backups").iterdir())
    before_events = list(events)
    with pytest.raises(release.ReleaseError, match="Invalid installed release record"):
        release.activate(checkout, "v1.1.0")
    assert state_path.read_bytes() == raw
    assert db.read_bytes() == db_bytes
    assert settings.read_bytes() == settings_bytes
    assert sorted(x.name for x in (checkout / ".matrix-personal" / "versions").iterdir()) == before_versions
    assert sorted(x.name for x in (checkout / ".matrix-personal" / "backups").iterdir()) == before_backups
    assert events == before_events
    assert not (checkout / ".matrix-personal" / ".operation-lock").exists()


def test_malformed_state_rejected_by_status_and_rollback(checkout: Path, fake_uv) -> None:
    release.activate(checkout, "v1.0.0")
    release.activate(checkout, "v1.1.0")
    state_path = checkout / ".matrix-personal" / "state.json"
    state = _state(checkout)
    state["previous"] = []
    raw = json.dumps(state).encode()
    state_path.write_bytes(raw)
    with pytest.raises(release.ReleaseError, match="Invalid installed release record"):
        release.status(checkout)
    with pytest.raises(release.ReleaseError, match="Invalid installed release record"):
        release.rollback(checkout)
    assert state_path.read_bytes() == raw


def test_dangling_state_symlink_is_not_uninitialized(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    try:
        path.symlink_to(tmp_path / "missing.json")
    except (OSError, NotImplementedError):
        pytest.skip("OS does not allow creating a test symlink")
    with pytest.raises(release.ReleaseError, match="symlinked personal release state"):
        release.read_state(path)
    assert path.is_symlink()


@pytest.mark.parametrize("payload", [
    '{"current":{}, "current":null, "previous":null}',
    '{"current":{"tag":"v1.0.0","tag":"v1.0.0","sha":"' + 'a' * 40
    + '","version":"1.0.0","python":"3.11"},"previous":null}',
])
def test_read_state_rejects_ambiguous_duplicate_json_keys(tmp_path: Path, payload: str) -> None:
    path = tmp_path / "state.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="Release state is invalid"):
        release.read_state(path)
    assert path.read_text(encoding="utf-8") == payload


def test_malformed_initial_state_is_not_reinitialized(checkout: Path, fake_uv) -> None:
    state_path = checkout / ".matrix-personal" / "state.json"
    state_path.parent.mkdir()
    original = b'{"current":{},"previous":null}\n'
    state_path.write_bytes(original)
    db = Path.home() / ".smart_alloc" / "years" / "smart_alloc_1405.sqlite"
    before_data = db.read_bytes()
    with pytest.raises(release.ReleaseError, match="Invalid installed release record"):
        release.activate(checkout, "v1.0.0")
    assert state_path.read_bytes() == original
    assert db.read_bytes() == before_data
    assert not (checkout / ".matrix-personal" / "versions").exists()
    assert not (checkout / ".matrix-personal" / "backups").exists()
    assert not (checkout / ".matrix-personal" / ".operation-lock").exists()


def test_valid_status_does_not_mutate_state(checkout: Path, fake_uv, capsys) -> None:
    release.status(checkout)
    assert json.loads(capsys.readouterr().out) == {"current": None, "previous": None}
    assert not (checkout / ".matrix-personal" / "state.json").exists()
    release.activate(checkout, "v1.0.0")
    state_path = checkout / ".matrix-personal" / "state.json"
    before = state_path.read_bytes()
    capsys.readouterr()
    release.status(checkout)
    assert json.loads(capsys.readouterr().out) == _state(checkout)
    assert state_path.read_bytes() == before


# The real Windows probe must use the candidate HEAD version, not the first
# proposed release's number. These fixtures never create Git tags or publish.
def _candidate_metadata(
    root: Path,
    version: str,
    *,
    lock_version: str | None = None,
    dated_entry: bool = True,
    python_pin: str = "3.11",
) -> None:
    _write(root, "pyproject.toml",
           '[project]\nname = "smart-student-allocation"\n'
           f'version = "{version}"\nrequires-python = ">=3.11"\n')
    _write(root, "uv.lock",
           'version = 1\nrequires-python = ">=3.11"\n'
           '[[package]]\nname = "smart-student-allocation"\n'
           f'version = "{lock_version if lock_version is not None else version}"\n'
           'source = { virtual = "." }\n')
    _write(root, ".python-version", python_pin + "\n")
    _write(root, "CHANGELOG.md", "## [Unreleased]\n"
           + (f"## [{version}] - 2026-11-07\n" if dated_entry else ""))


@pytest.mark.parametrize("version", ["0.1.0", "0.1.1"])
def test_candidate_version_selection_uses_valid_metadata(
    tmp_path: Path, version: str
) -> None:
    _candidate_metadata(tmp_path, version)
    assert select_candidate_identity(tmp_path) == (version, "3.11", f"v{version}")


def test_original_hardcoded_gate_rejects_valid_future_version(tmp_path: Path) -> None:
    """Direct discriminator: the old literal rejects a properly qualified 0.1.1."""
    _candidate_metadata(tmp_path, "0.1.1")
    files = [(tmp_path / name).read_bytes() for name in (
        "pyproject.toml", "uv.lock", ".python-version", "CHANGELOG.md"
    )]
    with pytest.raises(RuntimeError, match="Requested release version differs"):
        validate_version_identity(*files, required_release_version="0.1.0")
    assert select_candidate_identity(tmp_path) == ("0.1.1", "3.11", "v0.1.1")


def test_candidate_version_selection_rejects_lock_mismatch(tmp_path: Path) -> None:
    _candidate_metadata(tmp_path, "0.1.1", lock_version="0.1.0")
    with pytest.raises(RuntimeError, match="uv.lock project version"):
        select_candidate_identity(tmp_path)


def test_candidate_version_selection_rejects_missing_dated_entry(tmp_path: Path) -> None:
    _candidate_metadata(tmp_path, "0.1.1", dated_entry=False)
    with pytest.raises(RuntimeError, match="no dated changelog entry"):
        select_candidate_identity(tmp_path)


@pytest.mark.parametrize("version", ["0.1.1rc1", "01.1.0"])
def test_candidate_version_selection_rejects_controller_incompatible_tag(
    tmp_path: Path, version: str
) -> None:
    _candidate_metadata(tmp_path, version)
    with pytest.raises(RuntimeError, match="stable vX.Y.Z tag"):
        select_candidate_identity(tmp_path)


def test_candidate_version_selection_rejects_incompatible_python_pin(tmp_path: Path) -> None:
    _candidate_metadata(tmp_path, "0.1.1", python_pin="3.10")
    with pytest.raises(RuntimeError, match="does not satisfy requires-python"):
        select_candidate_identity(tmp_path)


# MATRIX-19: independent persisted-state predicates, not classifier self-tests.
@pytest.mark.parametrize("operation", ["activate", "rollback"])
@pytest.mark.parametrize("fault", [
    "precommit", "replace", "output", "lock", "dual", "temp",
    "interrupt-before", "interrupt-after", "interrupt-output", "interrupt-lock",
    "indeterminate", "indeterminate-after", "interrupt-preparation",
])
def test_matrix19_selection_lifecycle(checkout: Path, fake_uv, monkeypatch, capsys,
                                      operation: str, fault: str) -> None:
    import builtins
    import os

    events, _ = fake_uv
    release.activate(checkout, "v1.0.0")
    if operation == "rollback":
        release.activate(checkout, "v1.1.0")
    before = _state(checkout)
    target = "v1.1.0" if operation == "activate" else "v1.0.0"
    expected = {"current": {"tag": target, "version": target[1:], "python": "3.11",
                            "sha": _git(checkout, "rev-parse", f"{target}^{{commit}}")},
                "previous": before["current"] if operation == "activate" else None}
    argv = ["--repo", str(checkout), operation]
    if operation == "activate":
        argv.append(target)
    control = checkout / ".matrix-personal"
    marker = control / ".operation-lock"
    state_path = control / "state.json"
    reached: list[str] = []
    original_command = release.command
    original_replace = os.replace
    original_rmdir = Path.rmdir
    original_unlink = os.unlink
    original_read = release.read_state

    def command(args, *, cwd, capture=True):
        if args[0] == "uv" and fault in {"precommit", "dual", "interrupt-preparation"}:
            reached.append("primary")
            if fault == "interrupt-preparation":
                raise KeyboardInterrupt("injected preparation interruption")
            raise release.ReleaseError("injected primary")
        return original_command(args, cwd=cwd, capture=capture)

    def replace(src, dst, *args, **kwargs):
        if Path(dst) == state_path:
            if fault in {"replace", "temp", "interrupt-before", "indeterminate"}:
                reached.append("replace")
                if fault in {"interrupt-before", "indeterminate"}:
                    raise KeyboardInterrupt("injected replacement interruption")
                raise OSError("injected replacement")
            if fault in {"interrupt-after", "indeterminate-after"}:
                original_replace(src, dst, *args, **kwargs)
                reached.append("replace")
                raise KeyboardInterrupt("injected after replacement")
        return original_replace(src, dst, *args, **kwargs)

    def output(*args, **kwargs):
        if args and args[0] in {"ACTIVE", "ROLLED BACK"} and fault in {
            "output", "interrupt-output",
        }:
            reached.append("output")
            if fault == "interrupt-output":
                raise KeyboardInterrupt("injected output interruption")
            raise OSError("injected output")
        return builtins.print(*args, **kwargs)

    def rmdir(path):
        if path == marker and fault in {"lock", "dual", "interrupt-lock"}:
            reached.append("lock")
            if fault == "interrupt-lock":
                raise KeyboardInterrupt("injected lock interruption")
            raise OSError("injected lock")
        return original_rmdir(path)

    def unlink(path, *args, **kwargs):
        if fault == "temp" and Path(path).parent == control and str(path).endswith(".tmp"):
            reached.append("temp")
            raise OSError("injected temp cleanup")
        return original_unlink(path, *args, **kwargs)

    def read(path):
        if fault in {"indeterminate", "indeterminate-after"} and "replace" in reached:
            reached.append("reconcile")
            raise OSError("injected reconciliation failure")
        return original_read(path)

    capsys.readouterr()
    with monkeypatch.context() as m:
        m.setattr(release, "command", command)
        m.setattr(os, "replace", replace)
        m.setattr(Path, "rmdir", rmdir)
        m.setattr(os, "unlink", unlink)
        m.setattr(release, "read_state", read)
        m.setattr(release, "print", output, raising=False)
        code = release.main(argv)
    captured = capsys.readouterr()
    committed = fault in {"output", "lock", "interrupt-after", "interrupt-output", "interrupt-lock", "indeterminate-after"}
    expected_reach = {
        "precommit": ["primary"], "replace": ["replace"], "output": ["output"],
        "lock": ["lock"], "dual": ["primary", "lock"], "temp": ["replace", "temp"],
        "interrupt-before": ["replace"], "interrupt-after": ["replace"],
        "interrupt-output": ["output"], "interrupt-lock": ["lock"],
        "indeterminate": ["replace", "reconcile"],
        "indeterminate-after": ["replace", "reconcile"],
        "interrupt-preparation": ["primary"],
    }[fault]
    assert reached == expected_reach
    after = _state(checkout)
    assert after == (expected if committed else before)
    assert code == (3 if fault.startswith("indeterminate") else 2 if committed else 1)
    if fault.startswith("indeterminate"):
        assert "INDETERMINATE" in captured.err
        assert "reconciliation failure" in captured.err
    elif committed:
        assert "COMMITTED DEGRADED" in captured.err
    else:
        assert "PERSONAL RELEASE FAILED" in captured.err
    if fault == "dual":
        assert "injected primary" in captured.err and "injected lock" in captured.err
    if fault == "temp":
        assert "injected replacement" in captured.err and "injected temp cleanup" in captured.err
        assert len(list(control.glob(".state-*.tmp"))) == 1
    locked = fault in {"lock", "dual", "interrupt-lock", "indeterminate", "indeterminate-after"}
    assert marker.is_dir() == locked
    backups = sorted(p.name for p in (control / "backups").iterdir())
    assert all((control / "backups" / name / "README.txt").is_file() for name in backups)
    if locked:
        assert release.main(argv) == 1
        assert marker.is_dir() and _state(checkout) == after
        assert release.main(["--repo", str(checkout), "start"]) == 1
        assert marker.is_dir() and _state(checkout) == after
        # Fixture-only legitimate recovery after the operation has ended and
        # authoritative state is independently readable.
        marker.rmdir()
    n_events = len(events)
    retry = release.main(argv)
    assert _state(checkout) == expected
    if committed:
        assert retry == (0 if operation == "activate" else 1)
        assert len(events) == n_events
        assert sorted(p.name for p in (control / "backups").iterdir()) == backups
    else:
        assert retry == 0
    with sqlite3.connect(Path.home() / ".smart_alloc" / "years" /
                         "smart_alloc_1405.sqlite") as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT value FROM personal").fetchone()[0] == "synthetic-kept"
    print("MATRIX19", operation, fault, "before", before, "after", after,
          "exit", code, "reached", reached, "lock", locked, "backups", len(backups),
          "retry", retry, "diagnostics", captured.err)


@pytest.mark.parametrize("app_exit", [0, 17])
@pytest.mark.parametrize("cleanup_fault", [False, True])
def test_matrix19_start_preserves_app_status(checkout: Path, fake_uv, monkeypatch,
                                             capsys, app_exit: int, cleanup_fault: bool) -> None:
    release.activate(checkout, "v1.0.0")
    before = _state(checkout)
    marker = checkout / ".matrix-personal" / ".operation-lock"
    original_run = subprocess.run
    original_rmdir = Path.rmdir
    reached: list[str] = []

    def run(args, *a, **kw):
        if args[0] == "uv" and "-m" in args:
            assert marker.is_dir()
            reached.append("app")
            # Real child exit, with a synthetic application instead of Qt.
            return original_run([sys.executable, "-c", f"raise SystemExit({app_exit})"],
                                cwd=kw["cwd"], check=False)
        return original_run(args, *a, **kw)

    def rmdir(path):
        if path == marker and cleanup_fault:
            reached.append("cleanup")
            raise OSError("injected start cleanup")
        return original_rmdir(path)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(Path, "rmdir", rmdir)
    capsys.readouterr()
    code = release.main(["--repo", str(checkout), "start"])
    err = capsys.readouterr().err
    assert reached == (["app", "cleanup"] if cleanup_fault else ["app"])
    assert code == (app_exit or int(cleanup_fault))
    assert _state(checkout) == before
    assert marker.is_dir() == cleanup_fault
    if app_exit:
        assert f"Application returned nonzero exit status {app_exit}" in err
    if cleanup_fault:
        assert "injected start cleanup" in err


@pytest.mark.skipif(sys.platform != "win32", reason="Actual Windows CMD process boundary")
def test_matrix19_windows_wrapper_degraded_and_indeterminate(checkout: Path, tmp_path: Path) -> None:
    """Run the existing CMD wrapper, actual uv, and narrow child-only fault injection."""
    import os

    root = Path(__file__).resolve().parents[2]
    release.activate(checkout, "v1.0.0")
    initial = _state(checkout)["current"]
    release.activate(checkout, "v1.1.0")
    before = _state(checkout)
    control = checkout / ".matrix-personal"
    marker = control / ".operation-lock"
    observer = tmp_path / "matrix19_observer"
    observer.mkdir()
    reached = tmp_path / "matrix19_reached.txt"
    # This test-only Python startup observer touches only the synthetic state
    # path and the exact postcommit output. It is never shipped in the controller.
    (observer / "sitecustomize.py").write_text(
        """
import builtins
import os
from pathlib import Path

mode = os.environ.get("MATRIX19_FAULT")
state = Path(os.environ["MATRIX19_STATE"])
witness = Path(os.environ["MATRIX19_REACHED"])
original_print = builtins.print
original_replace = os.replace
original_read = Path.read_text
attempted = False

def print_fault(*args, **kwargs):
    if mode == "output" and args and args[0] == "ROLLED BACK":
        witness.write_text("output", encoding="utf-8")
        raise OSError("matrix19 child output failure")
    return original_print(*args, **kwargs)

def replace_fault(src, dst, *args, **kwargs):
    global attempted
    if mode == "unknown" and Path(dst) == state:
        attempted = True
        witness.write_text("replace", encoding="utf-8")
        raise KeyboardInterrupt("matrix19 child interruption")
    return original_replace(src, dst, *args, **kwargs)

def read_fault(path, *args, **kwargs):
    if attempted and path == state:
        witness.write_text("replace,reconcile", encoding="utf-8")
        raise OSError("matrix19 child reconciliation failure")
    return original_read(path, *args, **kwargs)

builtins.print = print_fault
os.replace = replace_fault
Path.read_text = read_fault
""",
        encoding="utf-8",
    )
    env = os.environ.copy() | {
        "PYTHONPATH": str(observer),
        "MATRIX19_STATE": str(control / "state.json"),
        "MATRIX19_REACHED": str(reached),
    }

    def invoke(*args: str, fault: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(["cmd.exe", "/d", "/c", "call", "Matrix-Personal.cmd",
                               "--repo", str(checkout), *args], cwd=root,
                              env=env | {"MATRIX19_FAULT": fault},
                              text=True, capture_output=True, check=False)

    unknown = invoke("rollback", fault="unknown")
    assert reached.read_text(encoding="utf-8") == "replace,reconcile"
    assert unknown.returncode == 3 and "INDETERMINATE" in unknown.stderr
    assert _state(checkout) == before and marker.is_dir()
    blocked = invoke("rollback")
    assert blocked.returncode == 1 and marker.is_dir() and _state(checkout) == before
    # Synthetic fixture: prior process ended and the state has been reconciled.
    marker.rmdir()
    degraded = invoke("rollback", fault="output")
    assert reached.read_text(encoding="utf-8") == "output"
    assert degraded.returncode == 2 and "COMMITTED DEGRADED" in degraded.stderr
    assert _state(checkout) == {"current": initial, "previous": None}
    assert not marker.exists()
    retry = invoke("rollback")
    assert retry.returncode == 1 and "No previous installed version" in retry.stderr
    assert _state(checkout) == {"current": initial, "previous": None}
    status = invoke("status")
    assert status.returncode == 0 and json.loads(status.stdout) == _state(checkout)
    print("MATRIX19 Windows CMD exit evidence", unknown.returncode, blocked.returncode,
          degraded.returncode, retry.returncode, status.returncode,
          unknown.stderr, degraded.stderr, retry.stderr)


def test_matrix19_real_closed_stdout_process(checkout: Path, fake_uv, tmp_path: Path) -> None:
    """A real closed pipe must not turn a known committed exit into Python exit 120."""
    release.activate(checkout, "v1.0.0")
    before = _state(checkout)
    root = Path(__file__).resolve().parents[2]
    target_sha = _git(checkout, "rev-parse", "v1.1.0^{commit}")
    # The child performs real controller/Git/SQLite operations; uv alone is
    # simulated, like the existing synthetic test fixture. The pipe is real.
    script = """
import runpy
import subprocess
import sys
from pathlib import Path

real_run = subprocess.run
def synthetic_uv(args, *a, **kw):
    if args[0] == "uv":
        if args[1] == "sync":
            (Path(kw["cwd"]) / ".venv").mkdir(exist_ok=True)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
    return real_run(args, *a, **kw)

subprocess.run = synthetic_uv
sys.stdin.readline()  # Parent has closed the read end before permitting work.
sys.argv = ["personal_release", "--repo", sys.argv[1], "activate", "v1.1.0"]
runpy.run_module("tools.personal_release", run_name="__main__")
"""
    stderr = tmp_path / "matrix19-closed-stdout.stderr"
    with (
        stderr.open("wb") as diagnostics,
        subprocess.Popen([sys.executable, "-c", script, str(checkout)], cwd=root,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=diagnostics) as child,
    ):
        assert child.stdout is not None and child.stdin is not None
        child.stdout.close()
        child.stdin.write(b"go\n")
        child.stdin.close()
        code = child.wait(timeout=90)
    err = stderr.read_text(encoding="utf-8", errors="replace")
    after = _state(checkout)
    assert after["current"]["sha"] == target_sha
    assert after["current"]["tag"] == "v1.1.0"
    assert after["previous"] == before["current"]
    assert code == 2 and "COMMITTED DEGRADED" in err
    assert not (checkout / ".matrix-personal" / ".operation-lock").exists()
    print("MATRIX19 closed stdout actual OS exit", code, "before", before, "after", after, err)


def _matrix19_tree_snapshot(root: Path) -> dict[str, bytes | None]:
    """Independent snapshot of the small disposable fixture, not classifier output."""
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


@pytest.mark.parametrize("wrapper", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(
        sys.platform != "win32", reason="Actual Windows CMD process boundary")),
])
def test_matrix19_cli_syntax_nonmutating(
    checkout: Path, fake_uv, tmp_path: Path, wrapper: bool,
) -> None:
    """Exercise actual helper/CMD process, not only in-process argparse."""
    import os

    release.activate(checkout, "v1.0.0")
    release.activate(checkout, "v1.1.0")
    before = _state(checkout)
    root = Path(__file__).resolve().parents[2]
    home = Path.home() / ".smart_alloc"
    snapshot = _matrix19_tree_snapshot(checkout)
    personal = _matrix19_tree_snapshot(home)
    observer = tmp_path / "syntax_observer"
    observer.mkdir()
    witness = tmp_path / "syntax_witness.txt"
    (observer / "sitecustomize.py").write_text(
        """
import os
import sys
from pathlib import Path

witness = Path(os.environ["MATRIX19_SYNTAX_WITNESS"])
def record(message):
    with witness.open("a", encoding="utf-8") as stream:
        stream.write(message + "\\n")

def audit(event, args):
    if event in {"subprocess.Popen", "os.mkdir", "os.rmdir", "os.rename", "os.remove"}:
        record(event)

record("observer-ready")
sys.addaudithook(audit)
""",
        encoding="utf-8",
    )
    env = os.environ.copy() | {
        "PYTHONPATH": str(observer),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MATRIX19_SYNTAX_WITNESS": str(witness),
    }
    command = (["cmd.exe", "/d", "/c", "call", "Matrix-Personal.cmd"]
               if wrapper else [sys.executable, "-m", "tools.personal_release"])
    cases = [
        (["activate", "v1.0.0", "extra"], 4, "unrecognized arguments"),
        (["rollback", "--unknown"], 4, "unrecognized arguments"),
        (["activate"], 4, "An explicit approved version is required"),
        (["rollback", "v1.0.0"], 4, "Unexpected version argument"),
        (["--help"], 0, "usage:"),
    ]
    for argv, expected, diagnostic in cases:
        witness.write_text("", encoding="utf-8")
        result = subprocess.run(
            [*command, "--repo", str(checkout), *argv], cwd=root, env=env,
            text=True, capture_output=True, check=False, timeout=90,
        )
        assert result.returncode == expected, (argv, result.stdout, result.stderr)
        output = result.stderr if expected else result.stdout
        assert diagnostic in output and "usage:" in output
        # The child observer must execute and detect even transient lock/command actions.
        events = witness.read_text(encoding="utf-8").splitlines()
        assert events and set(events) == {"observer-ready"}, events
        assert _state(checkout) == before
        assert _matrix19_tree_snapshot(checkout) == snapshot
        assert _matrix19_tree_snapshot(home) == personal
        print("MATRIX19 syntax process", wrapper, argv, result.returncode, output)


def test_matrix19_already_selected_degraded(
    checkout: Path, fake_uv, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    events, _ = fake_uv
    release.activate(checkout, "v1.0.0")
    release.activate(checkout, "v1.1.0")
    before = _state(checkout)
    control = checkout / ".matrix-personal"
    snapshot = _matrix19_tree_snapshot(control)
    preparation = list(events)
    reached: list[str] = []

    def fail_output(*args, **kwargs):
        if args and args[0] == "Already active:":
            reached.append("already-selected-output")
            raise OSError("injected already-selected output failure")
        print(*args, **kwargs)

    capsys.readouterr()
    with monkeypatch.context() as patch:
        patch.setattr(release, "print", fail_output, raising=False)
        code = release.main(["--repo", str(checkout), "activate", "v1.1.0"])
    err = capsys.readouterr().err
    assert reached == ["already-selected-output"]
    assert code == 2 and "ALREADY SELECTED, DEGRADED" in err
    assert "injected already-selected output failure" in err
    assert _state(checkout) == before
    assert _matrix19_tree_snapshot(control) == snapshot
    assert events == preparation
    assert release.main(["--repo", str(checkout), "activate", "v1.1.0"]) == 0
    assert _state(checkout) == before and events == preparation
    assert _matrix19_tree_snapshot(control) == snapshot
