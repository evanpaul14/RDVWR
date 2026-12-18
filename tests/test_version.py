import re
import sys
import os

from core.version import BUILD, VERSION

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
import release  # noqa: E402


def test_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)


def test_bump():
    assert release.bump("1.4.7", "patch") == "1.4.8"
    assert release.bump("1.4.7", "minor") == "1.5.0"
    assert release.bump("1.4.7", "major") == "2.0.0"


def test_stamp_changelog():
    text = "# Changelog\n\n## Unreleased\n\n- Fix a thing\n\n## 1.0.0 - 2026-01-01\n\n- Old\n"
    out = release.stamp_changelog(text, "1.0.1", "2026-02-02")
    assert "## Unreleased\n\n## 1.0.1 - 2026-02-02\n\n- Fix a thing\n\n## 1.0.0" in out


def test_stamp_changelog_requires_entries():
    try:
        release.stamp_changelog("## Unreleased\n\n## 1.0.0 - x\n- a\n", "1.0.1", "d")
    except SystemExit:
        return
    raise AssertionError("empty Unreleased should refuse")


def test_healthz_reports_version():
    from app import app
    body = app.test_client().get("/healthz").get_json()
    assert body["version"] == VERSION
    assert body["build"] == BUILD and BUILD.startswith(VERSION.split(".")[0])


def test_app_build_env_overrides_describe(monkeypatch):
    import importlib
    import core.config
    import core.version
    monkeypatch.setattr(core.config, "APP_BUILD", "9.9.9-3-gabc1234")
    try:
        assert importlib.reload(core.version).BUILD == "9.9.9-3-gabc1234"
    finally:
        monkeypatch.undo()
        importlib.reload(core.version)
