"""The app's version.

VERSION is the release version: the single line in the VERSION file at the repo root. Bump it
with `python scripts/release.py`, not by hand.
BUILD identifies what is actually running: `git describe` on a checkout, e.g. `1.2.0-14-g5e0a932`
(14 commits past v1.2.0), or just `1.2.0` exactly on the tag. In the Docker image, which has no git, it is the APP_BUILD build arg, else VERSION."""
import os
import subprocess

from core.config import APP_BUILD

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read():
    try:
        with open(os.path.join(_ROOT, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "unknown"
    except OSError:
        return "unknown"


def _describe(fallback):
    try:
        out = subprocess.run(["git", "describe", "--tags", "--match", "v[0-9]*"], cwd=_ROOT,
                             capture_output=True, text=True, timeout=2, check=False).stdout.strip()
    except Exception:
        return fallback
    return out[1:] if out.startswith("v") else fallback


VERSION = _read()
BUILD = APP_BUILD or _describe(VERSION)
