"""Regression controls for the v0.2.0 documentation and actual release-note consumer."""

import re
from pathlib import Path

import pytest

from tools.ci.github_release import notes_for

ROOT = Path(__file__).resolve().parents[2]
SHA = "0123456789abcdef0123456789abcdef01234567"  # synthetic link for consumer test
TRANSIENT = "Candidate for review and Windows two-version qualification. Release publication requires a separate Owner decision."


def _assert_readme(text: str) -> None:
    assert not re.search(r"\bversion\s*=\s*v?\d+\.\d+\.\d+", text)
    assert "هدف آماده‌شدهٔ اولین Release شخصی" not in text
    assert "هدف نسخهٔ نخست شخصی" not in text
    assert "اولین هدف انتشار شخصی" not in text
    assert "`v0.1.0` در ۲۰۲۶-۱۱-۰۷ منتشر شده است" in text
    _assert_lifecycle(text)
    assert "`project.version`" in text and "`version=X.Y.Z`" in text
    assert "SHA" in text and "`main`" in text
    assert "uv sync --locked" in text and "uv run --locked python -m app.main" in text
    assert "Matrix-Personal.cmd" in text


def _assert_lifecycle(text: str) -> None:
    assert "Tag/Release رسمی GitHub" in text
    assert "SHA دقیق سورس" in text and "تأیید Owner" in text
    for transient in ("در این بازبینی فقط کاندیداست", "در این بازبینی نسخهٔ کاندیدای منتشرنشده است",
                      "فعلاً فقط کاندیداست", "هنوز تگ رسمی ندارد"):
        assert transient not in text
    assert "روی رایانهٔ واقعی" in text


def test_v020_012_operator_guide_lifecycle() -> None:
    guide = (ROOT / "docs/PERSONAL_RELEASE_GIT_UV.fa.md").read_text(encoding="utf-8")
    _assert_lifecycle(guide)
    assert "احراز نشده است، فرمان فعال‌سازی را روی رایانهٔ واقعی اجرا نکنید" in guide
    assert "متادیتای سورس به‌تنهایی اثبات انتشار نیست" in guide


@pytest.mark.parametrize("old", ["در این بازبینی فقط کاندیداست", "در این بازبینی نسخهٔ کاندیدای منتشرنشده است",
                                  "فعلاً فقط کاندیداست", "هنوز تگ رسمی ندارد"])
def test_v020_012_rejects_stale_publication_claim(old: str) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        _assert_lifecycle(readme + f"\n`v0.2.0` {old}")


def test_v020_015_coexisting_incorrect_actionable_version_rejected() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        _assert_readme(readme + "\nRun with version=0.9.9")


def _assert_notes(text: str) -> None:
    assert TRANSIENT not in text
    assert "Passing the new Windows checks is required evidence" not in text
    assert "Incorporates the merged optional-Roster presence control" in text
    assert "Retains the year-scoped prior-year Roster file reference" in text
    assert "Incorporates SQLite reference-readiness and GroupCode observation fixes" in text
    assert "disposable Windows Git+uv qualification" in text
    assert "database-schema downgrades are not automatically restored" in text
    assert "v0.2.0 was published" not in text
    assert "## Historical entry:" not in text


def test_v020_006_actual_readme_guidance() -> None:
    _assert_readme((ROOT / "README.md").read_text(encoding="utf-8"))


def test_v020_006_stale_actionable_instruction_rejected() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        _assert_readme(text.replace("version=X.Y.Z", "version=0.1.0"))


def test_v020_007_actual_notes_consumer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    _assert_notes(notes_for("0.2.0", SHA))


def test_v020_007_real_transient_banner_falsifies_output_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = "## [0.2.0] - 2026-11-13\n"
    assert heading in source
    (tmp_path / "CHANGELOG.md").write_text(
        source.replace(heading, f"{heading}\n> {TRANSIENT}\n"), encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    result = notes_for("0.2.0", SHA)
    assert TRANSIENT in result  # Original consumer would still admit defective source.
    with pytest.raises(AssertionError):
        _assert_notes(result)
