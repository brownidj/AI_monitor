import json
import plistlib
import shutil

from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_ide_assignments import ASSIGNMENT, FIRST, PATH, cards
from test_ide_detection import installed_app, profile
from test_overview import NOW

from app.collectors.jetbrains_ide_settings import installed_ides
from app.main import create_app


def test_current_installed_versions_are_visible_and_old_profiles_are_details_only(tmp_path):
    config = settings(tmp_path)
    apps = config.jetbrains_application_roots[0]
    # App filenames can be renamed; the exact version and profile come from product metadata.
    installed_app(apps / "dev/JetBrains", "PyCharm2026.3", bundle_name="Renamed IDE.app")
    installed_app(apps, "CLion2026.3", version="2026.3.2.1")
    profile(config.jetbrains_settings_root, "PyCharm2026.3")
    profile(config.jetbrains_settings_root, "CLion2026.2")
    profile(config.jetbrains_settings_root, "CLion2026.3")
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        usage = cards(client)[FIRST]["ide_usage"]
        assert usage["ides"] == ["CLion 2026.3.2.1", "PyCharm 2026.3"]
        assert [row["display_name"] for row in usage["old_profiles"]] == ["CLion 2026.2"]
        assert "CLion 2026.2" not in usage["detected_ides"]


def test_uninstalling_a_version_moves_its_saved_profile_to_details_on_next_check(tmp_path):
    config = settings(tmp_path)
    app = installed_app(config.jetbrains_application_roots[0])
    profile(config.jetbrains_settings_root)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        assert cards(client)[FIRST]["ide_usage"]["ides"] == ["PyCharm 2026.3"]
        shutil.rmtree(app)
        usage = cards(client)[FIRST]["ide_usage"]
        assert usage["ides"] == []
        assert usage["old_profiles"][0]["display_name"] == "PyCharm 2026.3"


def test_manual_fallback_only_displays_verified_installed_versions(tmp_path):
    config = settings(tmp_path)
    installed_app(config.jetbrains_application_roots[0], "CLion2026.3", version="2026.3.2.1")
    profile(config.jetbrains_settings_root, "CLion2026.2")
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        saved = client.put(
            PATH,
            headers=HEADERS,
            json=ASSIGNMENT
            | {
                "ides": ["CLion", "CLion 2026.2", "Unknown IDE"],
            },
        ).json()
        usage = cards(client)[FIRST]["ide_usage"]
        assert usage["ides"] == ["CLion 2026.3.2.1"]
        assert usage["manual_ides"] == ["CLion 2026.3.2.1"]
        assert usage["hidden_manual_ides"] == ["CLion 2026.2", "Unknown IDE"]
        assert usage["old_profiles"][0]["display_name"] == "CLion 2026.2"
        assert cards(client)[FIRST]["ide_assignments"] == saved


def test_duplicate_bundles_share_one_version_and_ide_bundles_are_not_searched_recursively(tmp_path):
    installed_app(tmp_path, bundle_name="PyCharm.app")
    installed_app(tmp_path, bundle_name="PyCharm Copy.app")
    # A nested helper is not another independently installed IDE.
    installed_app(tmp_path / "PyCharm.app/Contents/Helpers", "CLion2026.2")
    found = installed_ides([tmp_path])
    assert len(found) == 1
    assert found[0]["display_name"] == "PyCharm 2026.3"


def test_invalid_or_unrelated_bundle_metadata_is_not_installation_evidence(tmp_path):
    malformed = installed_app(tmp_path, bundle_name="Malformed plist.app")
    (malformed / "Contents/Info.plist").write_bytes(b"<?xml version='1.0'?><plist><dict>")
    bad = installed_app(tmp_path, bundle_name="Corrupt.app")
    (bad / "Contents/Resources/product-info.json").write_text("invalid json")
    unrelated = installed_app(tmp_path, bundle_name="Unrelated.app")
    (unrelated / "Contents/Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": "com.unrelated.app"})
    )
    unknown = installed_app(tmp_path, bundle_name="Unknown product.app")
    (unknown / "Contents/Resources/product-info.json").write_text(
        json.dumps({"dataDirectoryName": "SomethingElse2026.3", "version": "2026.3"})
    )
    assert installed_ides([tmp_path]) == []
