"""scripts/update_app_versions.py: the Android build list the OAuth devices claim to be."""
import json
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import update_app_versions as uav  # noqa: E402
from reddit.client import _ANDROID_APP_VERSIONS  # noqa: E402


def _pool(strings, utf8):
    data, offsets = b"", []
    for s in strings:
        offsets.append(len(data))
        if utf8:
            raw = s.encode()
            data += bytes([len(s), len(raw)]) + raw + b"\0"
        else:
            data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    header = 28
    strings_start = header + 4 * len(strings)
    body = struct.pack(f"<{len(strings)}I", *offsets) + data
    return struct.pack("<HHIIIIII", 0x0001, header, header + len(body), len(strings), 0,
                       0x100 if utf8 else 0, strings_start, 0) + body


def _axml(name="2026.45.0", code=2645021, utf8=False, blank_names=False, code_type=0x10):
    """A minimal binary AndroidManifest.xml: <manifest versionCode=.. versionName=..>."""
    attr_names = ["", ""] if blank_names else ["versionCode", "versionName"]
    strings = attr_names + ["manifest", name, "package"]
    chunks = _pool(strings, utf8)
    res_map = struct.pack("<II", 0x0101021B, 0x0101021C)
    chunks += struct.pack("<HHI", 0x0180, 8, 8 + len(res_map)) + res_map
    attrs = (struct.pack("<IIIHBBI", 0xFFFFFFFF, 0, 0xFFFFFFFF, 8, 0, code_type, code)
             + struct.pack("<IIIHBBI", 0xFFFFFFFF, 1, 3, 8, 0, 0x03, 3))
    ext = struct.pack("<IIHHHHHH", 0xFFFFFFFF, 2, 20, 20, 2, 0, 0, 0)
    el = ext + attrs
    chunks += struct.pack("<HHIII", 0x0102, 16, 16 + len(el), 1, 0xFFFFFFFF) + el
    return struct.pack("<HHI", 0x0003, 8, 8 + len(chunks)) + chunks


def _apk(tmp_path, name, manifest):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        if manifest is not None:
            z.writestr("AndroidManifest.xml", manifest)
        z.writestr("classes.dex", b"")
    return str(path)


def test_reads_version_from_utf16_manifest():
    assert uav.manifest_version(_axml()) == ("2026.45.0", 2645021)


def test_reads_version_from_utf8_manifest():
    assert uav.manifest_version(_axml(utf8=True)) == ("2026.45.0", 2645021)


def test_blanked_attribute_names_fall_back_to_resource_ids():
    assert uav.manifest_version(_axml(blank_names=True)) == ("2026.45.0", 2645021)


def test_hex_version_code():
    assert uav.manifest_version(_axml(code_type=0x11)) == ("2026.45.0", 2645021)


def test_apk_version_skips_splits_without_a_manifest_or_name(tmp_path):
    apks = [_apk(tmp_path, "config.apk", None), _apk(tmp_path, "odd.apk", _axml(name="beta-1")),
            _apk(tmp_path, "base.apk", _axml())]
    assert uav.apk_version(apks) == "Version 2026.45.0/Build 2645021"
    assert uav.apk_version(apks[:2]) is None


def test_merge_orders_newest_first_and_drops_old_builds():
    old = ["Version 2026.40.0/Build 2640001", "Version 2026.30.0/Build 2630001",
           "Version 2026.33.0/Build 2633001", "garbage"]
    assert uav.merged(old, "Version 2026.45.0/Build 2645021") == [
        "Version 2026.45.0/Build 2645021", "Version 2026.40.0/Build 2640001", "Version 2026.33.0/Build 2633001"]


def test_merge_across_new_year():
    got = uav.merged(["Version 2026.50.0/Build 2650001", "Version 2026.30.0/Build 2630001"],
                     "Version 2027.2.0/Build 2702001")
    assert got == ["Version 2027.2.0/Build 2702001", "Version 2026.50.0/Build 2650001"]


def test_merge_keeps_an_already_listed_build_once():
    versions = ["Version 2026.45.0/Build 2645021"]
    assert uav.merged(versions, versions[0]) == versions


def test_main_writes_the_file(tmp_path, monkeypatch):
    f = tmp_path / "v.json"
    f.write_text(json.dumps(["Version 2026.40.0/Build 2640001"]))
    monkeypatch.setattr(uav, "VERSIONS_FILE", f)
    assert uav.main([_apk(tmp_path, "base.apk", _axml())]) == 0
    assert json.loads(f.read_text())[0] == "Version 2026.45.0/Build 2645021"
    assert uav.main([_apk(tmp_path, "none.apk", None)]) == 1


def test_shipped_list_is_well_formed_and_recent():
    assert _ANDROID_APP_VERSIONS
    assert all(uav.ENTRY_RE.fullmatch(v) for v in _ANDROID_APP_VERSIONS)
    assert uav.merged(_ANDROID_APP_VERSIONS, None) == _ANDROID_APP_VERSIONS
