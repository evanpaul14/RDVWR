"""Cut a release: bump VERSION, date the CHANGELOG's Unreleased section, commit and tag.

    python scripts/release.py patch|minor|major [--dry-run]

Run it on a clean main. It does not push; `git push --follow-tags` then triggers
.github/workflows/release.yml, which publishes the GitHub release from the CHANGELOG section."""
import datetime
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(ROOT, "VERSION")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")


def bump(version, part):
    major, minor, patch = (int(n) for n in version.split("."))
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def stamp_changelog(text, new, today):
    """Rename '## Unreleased' to the new version and open a fresh empty Unreleased above it."""
    m = re.search(r"^## Unreleased\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m or not m.group(1).strip():
        raise SystemExit("CHANGELOG.md has no entries under '## Unreleased'; add them first.")
    return text.replace(m.group(0), f"## Unreleased\n\n## {new} - {today}\n\n{m.group(1).strip()}\n\n", 1)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    dry = "--dry-run" in argv
    if len(args) != 1 or args[0] not in ("patch", "minor", "major"):
        raise SystemExit(__doc__)
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Working tree has uncommitted changes; commit or stash them first.")
    old = open(VERSION_FILE, encoding="utf-8").read().strip()
    new = bump(old, args[0])
    changelog = stamp_changelog(open(CHANGELOG, encoding="utf-8").read(), new, datetime.date.today().isoformat())
    print(f"{old} -> {new}")
    if dry:
        return
    open(VERSION_FILE, "w", encoding="utf-8").write(new + "\n")
    open(CHANGELOG, "w", encoding="utf-8").write(changelog)
    git("add", "VERSION", "CHANGELOG.md")
    git("commit", "-m", f"Release {new}")
    git("tag", "-a", f"v{new}", "-m", f"v{new}")
    print(f"Committed and tagged v{new}. Push with: git push --follow-tags")


if __name__ == "__main__":
    main(sys.argv[1:])
