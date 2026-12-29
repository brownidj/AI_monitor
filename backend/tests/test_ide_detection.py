import json
import plistlib
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_ide_assignments import ASSIGNMENT, FIRST, PATH, cards, summaries
from test_overview import NOW

from app.collectors.jetbrains_ide_settings import read_selection, scan_ide_settings
from app.main import create_app
from app.models import JetBrainsLicence
from app.storage import Store

SECOND = "ETD75UI5I8"


def installed_app(root, profile_name="PyCharm2026.3", version=None, bundle_name=None):
    version = version or re.search(r"\d.*", profile_name)[0]
    bundle = root / (bundle_name or profile_name + ".app")
    resources = bundle / "Contents/Resources"
    resources.mkdir(parents=True, exist_ok=True)
    (bundle / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "com.jetbrains.fixture",
                "CFBundleShortVersionString": version,
            }
        )
    )
    (resources / "product-info.json").write_text(
        json.dumps(
            {
                "dataDirectoryName": profile_name,
                "version": version,
            }
        )
    )
    return bundle


def profile(root, name="PyCharm2026.3", identity=FIRST, components=None):
    path = root / name / "options" / "other.xml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if components is None:
        components = (
            '<component name="AipLicense">'
            f'<option name="licenseId" value="{identity}"/></component>'
        )
    path.write_text(f"<application>{components}</application>")
    return path


def test_allowlisted_selectors_and_versioned_profiles_are_read_without_modification(tmp_path):
    components = (
        f'<component name="AipLicense"><option name="licenseId" value="{FIRST}"/></component>'
        '<component name="JcpWorkspaceSelection">'
        f'<option name="accessLicenseId" value="{FIRST}"/>'
        '<option name="workspaceByLicense"><map>'
        '<entry key="ignored" value="private"/></map></option>'
        "</component>"
    )
    path = profile(tmp_path, components=components)
    saved = path.read_bytes()
    modified = path.stat().st_mtime_ns
    profile(tmp_path, "CLion2026.2", SECOND)
    scan = scan_ide_settings(tmp_path, {FIRST, SECOND}, NOW)
    results = {row["display_name"]: row for row in scan["profiles"]}
    assert results["PyCharm 2026.3"]["licence_id"] == FIRST
    assert results["CLion 2026.2"]["licence_id"] == SECOND
    assert all(row["status"] == "detected" for row in results.values())
    assert datetime.fromisoformat(scan["checked_at"]) == NOW
    assert results["PyCharm 2026.3"]["settings_updated_at"]
    assert path.read_bytes() == saved
    assert path.stat().st_mtime_ns == modified
    assert "private" not in str(scan)


def test_current_workspace_selector_works_without_legacy_aip_component(tmp_path):
    profile(
        tmp_path,
        components='<component name="JcpWorkspaceSelection">'
        f'<option name="accessLicenseId" value="{FIRST}"/></component>',
    )
    assert scan_ide_settings(tmp_path, {FIRST}, NOW)["profiles"][0]["licence_id"] == FIRST


@pytest.mark.parametrize(
    "components",
    [
        '<component name="ProductLicense">'
        '<option name="licenseId" value="V77PXJQ7DS"/></component>',
        '<component name="JcpWorkspaceSelection"><option name="workspaceByLicense">'
        '<map><entry key="V77PXJQ7DS" value="ignored"/></map></option></component>',
        '<component name="AipLicense"><option name="licenseId" value=""/></component>',
        '<component name="AipLicense"><option name="licenseId" value="V77PXJQ7DS"/></component>'
        '<component name="JcpWorkspaceSelection">'
        '<option name="accessLicenseId" value="ETD75UI5I8"/></component>',
    ],
)
def test_missing_or_conflicting_selectors_do_not_guess_a_licence(tmp_path, components):
    profile(tmp_path, components=components)
    row = scan_ide_settings(tmp_path, {FIRST, SECOND}, NOW)["profiles"][0]
    assert row["status"] == "unknown"
    assert row["licence_id"] is None
    assert row["reason"]


@pytest.mark.parametrize(
    "content",
    [
        b"<broken private='do-not-expose'>",
        b"x" * 1_048_577,
        b'<!DOCTYPE application [<!ENTITY x "private">]><application>&x;</application>',
        b'<unsupported><component name="AipLicense"><option name="licenseId" '
        b'value="V77PXJQ7DS"/></component></unsupported>',
    ],
)
def test_unrecognized_files_fail_closed_without_exposing_contents(tmp_path, content):
    path = profile(tmp_path)
    path.write_bytes(content)
    identity, _, error = read_selection(path)
    assert identity is None
    assert error
    assert "private" not in error
    assert "do-not-expose" not in error


def test_unavailable_missing_and_unreadable_files_are_safe(tmp_path, monkeypatch):
    assert scan_ide_settings(tmp_path / "absent", {FIRST}, NOW)["profiles"] == []
    assert scan_ide_settings(tmp_path / "absent", {FIRST}, NOW)["message"]
    (tmp_path / "WebStorm2026.3").mkdir()
    row = scan_ide_settings(tmp_path, {FIRST}, NOW)["profiles"][0]
    assert row["status"] == "unknown"
    assert read_selection(tmp_path / "missing.xml")[0] is None

    def denied(*args, **kwargs):
        raise PermissionError("private path")

    monkeypatch.setattr(Path, "open", denied)
    identity, _, error = read_selection(tmp_path / "unreadable.xml")
    assert identity is None
    assert error == "AI licence settings could not be read."


def test_scan_skips_links_and_unrelated_directories(tmp_path):
    root = tmp_path / "settings"
    target = tmp_path / "outside"
    external = profile(target)
    root.mkdir()
    (root / "PyCharm2026.3").symlink_to(target / "PyCharm2026.3", target_is_directory=True)
    linked = root / "CLion2026.3/options/other.xml"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(external)
    profile(root, "Unrelated2026.3")
    scan = scan_ide_settings(root, {FIRST}, NOW)
    assert len(scan["profiles"]) == 1
    assert scan["profiles"][0]["display_name"] == "CLion 2026.3"
    assert scan["profiles"][0]["status"] == "unknown"


def test_detection_moves_between_licences_and_manual_fallback_survives(tmp_path):
    config = settings(tmp_path)
    for name in ["PyCharm2026.3", "CLion2026.2", "WebStorm2026.3", "CLion2026.3"]:
        installed_app(config.jetbrains_application_roots[0], name)
    root = config.jetbrains_settings_root
    path = profile(root, identity=SECOND)
    profile(root, "CLion2026.2", SECOND)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        Store(config.database_path).put("jetbrains_licence", JetBrainsLicence(id=SECOND))
        manual = ASSIGNMENT | {"ides": ["PyCharm", "WebStorm", "CLion 2026.3"]}
        saved = client.put(PATH, headers=HEADERS, json=manual).json()
        first = cards(client)[FIRST]["ide_usage"]
        second = summaries(client)[SECOND]["ide_usage"]
        assert first["detected_ides"] == []
        assert first["manual_ides"] == ["WebStorm 2026.3", "CLion 2026.3"]
        assert first["overridden_manual_ides"] == ["PyCharm"]
        assert second["detected_ides"] == ["CLion 2026.2", "PyCharm 2026.3"]
        assert cards(client)[FIRST]["ide_assignments"] == saved
        # Re-read on each overview request; moving the selector is reflected without a restart.
        profile(root, identity=FIRST)
        assert cards(client)[FIRST]["ide_usage"]["detected_ides"] == ["PyCharm 2026.3"]
        assert cards(client)[SECOND]["ide_usage"]["detected_ides"] == ["CLion 2026.2"]
        path.write_text("<invalid")
        fallback = cards(client)[FIRST]["ide_usage"]
        assert fallback["detected_ides"] == []
        assert fallback["manual_ides"] == ["PyCharm 2026.3", "WebStorm 2026.3", "CLion 2026.3"]
        assert cards(client)[FIRST]["ide_assignments"] == saved


def test_unmonitored_selection_does_not_create_cards_or_reuse_stale_manual_assignment(tmp_path):
    config = settings(tmp_path)
    installed_app(config.jetbrains_application_roots[0])
    profile(config.jetbrains_settings_root, identity="UNMONITORED")
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=ASSIGNMENT | {"ides": ["PyCharm"]})
        result = cards(client)
        assert set(result) == {FIRST}
        usage = result[FIRST]["ide_usage"]
        assert usage["ides"] == []
        assert usage["overridden_manual_ides"] == ["PyCharm"]
        assert usage["unresolved_profiles"][0]["status"] == "unmonitored"
        assert "UNMONITORED" not in str(usage)


def test_clearing_manual_fallback_never_clears_detected_settings(tmp_path):
    config = settings(tmp_path)
    installed_app(config.jetbrains_application_roots[0])
    profile(config.jetbrains_settings_root)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=ASSIGNMENT | {"ides": []})
        usage = cards(client)[FIRST]["ide_usage"]
        assert usage["manual_empty"] is True
        assert usage["ides"] == ["PyCharm 2026.3"]
        client.delete(PATH, headers=HEADERS, params={"licence_id": FIRST})
        usage = cards(client)[FIRST]["ide_usage"]
        assert usage["manual_empty"] is False
        assert usage["ides"] == ["PyCharm 2026.3"]
