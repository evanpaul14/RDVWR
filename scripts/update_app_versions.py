#!/usr/bin/env python3
"""Add the Reddit Android app build in an APK to reddit/android_versions.json, the builds
the OAuth devices claim to be. Run by .github/workflows/update-gql-hash.yml on the APK it
already downloads:
    python3 update_app_versions.py <apk> [<apk> ...]
The version is read from AndroidManifest.xml, which an APK stores as binary XML (parsed
here directly, no Android tools). The list stays newest first, and builds more than
MAX_AGE_WEEKS older than the newest are dropped: an old build on a fresh token stands out.
Exits non-zero only when no APK names a version."""
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

VERSIONS_FILE = Path(__file__).parent.parent / "reddit" / "android_versions.json"
MAX_AGE_WEEKS = 12
MAX_ENTRIES = 40
# Reddit's version names are YEAR.WEEK.PATCH; anything else is not a release build.
NAME_RE = re.compile(r"(\d{4})\.(\d{1,2})\.(\d+)")
ENTRY_RE = re.compile(r"Version (\d{4})\.(\d{1,2})\.(\d+)/Build (\d+)")

RES_STRING_POOL, RES_XML_RESOURCE_MAP, RES_XML_START_ELEMENT = 0x0001, 0x0180, 0x0102
UTF8_FLAG = 0x100
TYPE_STRING, TYPE_INT_DEC, TYPE_INT_HEX = 0x03, 0x10, 0x11
# android:versionCode / android:versionName. Obfuscated manifests can blank the attribute
# names, but these resource ids still identify them.
ATTR_IDS = {0x0101021B: "versionCode", 0x0101021C: "versionName"}


def _len(b, i, wide):
    """A string pool length: one unit, or two when the first has its high bit set."""
    fmt, size, high = ("<H", 2, 0x8000) if wide else ("<B", 1, 0x80)
    (n,) = struct.unpack_from(fmt, b, i)
    if n & high:
        (low,) = struct.unpack_from(fmt, b, i + size)
        return ((n & ~high) << (8 * size)) | low, i + 2 * size
    return n, i + size


def _string_pool(b, start):
    count, _, flags, strings_start = struct.unpack_from("<IIII", b, start + 8)
    header_size = struct.unpack_from("<H", b, start + 2)[0]
    utf8 = bool(flags & UTF8_FLAG)
    out = []
    for k in range(count):
        (off,) = struct.unpack_from("<I", b, start + header_size + 4 * k)
        i = start + strings_start + off
        if utf8:
            _, i = _len(b, i, False)   # length in UTF-16 units, unused
            n, i = _len(b, i, False)
            out.append(b[i:i + n].decode("utf-8", "replace"))
        else:
            n, i = _len(b, i, True)
            out.append(b[i:i + 2 * n].decode("utf-16-le", "replace"))
    return out


def manifest_version(axml):
    """(versionName, versionCode) from a binary AndroidManifest.xml; None for a missing one."""
    strings, res_ids = [], []
    name = code = None
    pos = struct.unpack_from("<H", axml, 2)[0]   # past the file header
    while pos + 8 <= len(axml):
        kind, header_size, size = struct.unpack_from("<HHI", axml, pos)
        if size < 8:
            break
        if kind == RES_STRING_POOL:
            strings = _string_pool(axml, pos)
        elif kind == RES_XML_RESOURCE_MAP:
            res_ids = list(struct.unpack_from(f"<{(size - header_size) // 4}I", axml, pos + header_size))
        elif kind == RES_XML_START_ELEMENT:
            ext = pos + header_size
            _, el_name, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", axml, ext)
            if strings[el_name] == "manifest":
                for a in range(attr_count):
                    at = ext + attr_start + a * attr_size
                    _, a_name, raw, _, _, dtype, data = struct.unpack_from("<IIIHBBI", axml, at)
                    which = ATTR_IDS.get(res_ids[a_name]) if a_name < len(res_ids) else None
                    which = which or strings[a_name]
                    if which == "versionCode" and dtype in (TYPE_INT_DEC, TYPE_INT_HEX):
                        code = data
                    elif which == "versionName":
                        idx = data if dtype == TYPE_STRING else raw
                        if idx < len(strings):
                            name = strings[idx]
                return name, code
        pos += size
    return name, code


def apk_version(apks):
    """"Version <name>/Build <code>" for the release build in `apks` (split APKs share
    one version; the base one carries the name), or None."""
    for apk in apks:
        with zipfile.ZipFile(apk) as z:
            if "AndroidManifest.xml" not in z.namelist():
                continue
            name, code = manifest_version(z.read("AndroidManifest.xml"))
        if name and code and NAME_RE.fullmatch(name):
            return f"Version {name}/Build {code}"
    return None


def _week(entry):
    """Weeks since year 0 of a "Version YEAR.WEEK.x/Build n" entry, for age comparisons."""
    m = ENTRY_RE.fullmatch(entry)
    return int(m.group(1)) * 52 + int(m.group(2)) if m else None


def merged(versions, new):
    """`versions` with `new` added, newest build first, old and malformed builds dropped."""
    entries = {v for v in versions if _week(v) is not None}
    if new:
        entries.add(new)
    ordered = sorted(entries, key=lambda v: int(ENTRY_RE.fullmatch(v).group(4)), reverse=True)
    if not ordered:
        return []
    newest = max(_week(v) for v in ordered)
    return [v for v in ordered if newest - _week(v) <= MAX_AGE_WEEKS][:MAX_ENTRIES]


def main(apks):
    new = apk_version(apks)
    if not new:
        print("no release version found in the APKs", file=sys.stderr)
        return 1
    versions = json.loads(VERSIONS_FILE.read_text())
    updated = merged(versions, new)
    if updated == versions:
        print(f"{new}: already listed")
        return 0
    print(f"{new}: list now {len(updated)} builds, {updated[0]} to {updated[-1]}")
    VERSIONS_FILE.write_text(json.dumps(updated, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
