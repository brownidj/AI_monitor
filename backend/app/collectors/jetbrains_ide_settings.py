"""Read saved AI licence selectors from versioned JetBrains IDE profiles.

Only options/other.xml and two allowlisted component/option pairs are used.
No product activation files, credentials, sessions, projects or logs are read.
These are saved selections, not evidence of running IDEs or active billing.
"""

import json
import os
import plistlib
import re
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers.expat import ExpatError

from ..jetbrains import IDEAssignments

PRODUCTS = {
    "PyCharmCE": "PyCharm Community",
    "PyCharm": "PyCharm",
    "IntelliJIdea": "IntelliJ IDEA",
    "IdeaIC": "IntelliJ IDEA Community",
    "CLion": "CLion",
    "WebStorm": "WebStorm",
    "GoLand": "GoLand",
    "PhpStorm": "PhpStorm",
    "Rider": "Rider",
    "RubyMine": "RubyMine",
    "RustRover": "RustRover",
    "DataGrip": "DataGrip",
    "DataSpell": "DataSpell",
    "Aqua": "Aqua",
}
PROFILE = re.compile("(" + "|".join(PRODUCTS) + r")(\d{4}\.\d+(?:\.\d+)*(?:-EAP)?)")
SELECTORS = {("AipLicense", "licenseId"), ("JcpWorkspaceSelection", "accessLicenseId")}
LICENCE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
MAX_BYTES = 1_048_576


def installed_ides(application_roots: list[Path]) -> list[dict]:
    """Verify installed products and versions from app bundle metadata."""
    bundles = set()
    for application_root in application_roots:
        if application_root.suffix == ".app" and application_root.is_dir():
            bundles.add(application_root)
            continue
        for current, directories, _ in os.walk(application_root, followlinks=False):
            current_path = Path(current)
            if len(current_path.relative_to(application_root).parts) >= 6:
                directories[:] = []
                continue
            for name in directories[:]:
                if name.endswith(".app"):
                    bundles.add(current_path / name)
                    directories.remove(name)
                elif name.startswith("."):
                    directories.remove(name)
    found = {}
    for bundle in sorted(bundles):
        try:
            with (bundle / "Contents/Info.plist").open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                continue
            plist = plistlib.loads(raw)
            if not isinstance(plist, dict) or not str(
                plist.get("CFBundleIdentifier", "")
            ).lower().startswith("com.jetbrains."):
                continue
            with (bundle / "Contents/Resources/product-info.json").open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                continue
            product = json.loads(raw)
            profile = product.get("dataDirectoryName", "")
            version = product.get("version", "")
            match = PROFILE.fullmatch(profile) if isinstance(profile, str) else None
            if (
                match is None
                or not isinstance(version, str)
                or not re.fullmatch(r"\d{4}\.\d+(?:\.\d+)*(?:[- .A-Za-z0-9]*)?", version)
            ):
                continue
            ide = PRODUCTS[match[1]]
            found[(profile, version)] = {
                "ide": ide,
                "profile": profile,
                "version": version,
                "display_name": f"{ide} {version}",
            }
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            plistlib.InvalidFileException,
            ExpatError,
        ):
            continue
    return [found[key] for key in sorted(found)]


def read_selection(path: Path) -> tuple[str | None, str | None, str | None]:
    """Return a licence ID, file timestamp and a safe diagnostic without XML values."""
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return None, None, "Settings link was skipped."
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            return None, None, "Settings format is unsupported."
        root = ElementTree.fromstring(raw)
        if root.tag != "application":
            return None, None, "Settings format is unsupported."
        values = [
            option.get("value", "").strip()
            for component in root.findall("component")
            for option in component.findall("option")
            if (component.get("name"), option.get("name")) in SELECTORS
        ]
        if not values or not all(LICENCE_ID.fullmatch(value) for value in values):
            return None, None, "No verified AI licence selection found."
        if len(set(values)) != 1:
            return None, None, "Saved AI licence selectors disagree."
        updated = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
        return values[0], updated, None
    except FileNotFoundError:
        return None, None, "No saved AI licence settings found."
    except (OSError, ElementTree.ParseError, ValueError, OverflowError):
        return None, None, "AI licence settings could not be read."


def scan_ide_settings(
    root: Path,
    known_licences: set[str],
    now: datetime,
    application_roots: list[Path] | None = None,
) -> dict:
    profiles = []
    installations = installed_ides(application_roots or [])
    installed_profiles = {row["profile"] for row in installations}
    message = ""
    try:
        directories = sorted(root.iterdir(), key=lambda path: path.name)
    except OSError:
        directories = []
        message = "JetBrains IDE settings folder is unavailable."
    for directory in directories:
        match = PROFILE.fullmatch(directory.name)
        if match is None or directory.is_symlink() or not directory.is_dir():
            continue
        product, version = match.groups()
        identity, updated, error = read_selection(directory / "options" / "other.xml")
        status = "unknown" if error else "detected" if identity in known_licences else "unmonitored"
        profiles.append(
            {
                "ide": PRODUCTS[product],
                "version": version,
                "profile": directory.name,
                "display_name": f"{PRODUCTS[product]} {version}",
                "installed": directory.name in installed_profiles,
                "status": status,
                "licence_id": identity if status == "detected" else None,
                "settings_updated_at": updated,
                "reason": error
                or ("Selected AI licence is not monitored." if status == "unmonitored" else ""),
            }
        )
    if not profiles and not message:
        message = "No supported JetBrains IDE profiles found."
    # Installed IDEs may not have saved any licence settings yet.
    saved_names = {row["profile"] for row in profiles}
    for installation in installations:
        if installation["profile"] not in saved_names:
            profiles.append(
                installation
                | {
                    "installed": True,
                    "status": "unknown",
                    "licence_id": None,
                    "settings_updated_at": None,
                    "reason": "No saved AI licence settings found.",
                }
            )
            saved_names.add(installation["profile"])
    return {
        "checked_at": now.isoformat(),
        "profiles": profiles,
        "installations": installations,
        "message": message,
    }


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def ide_usage(scan: dict, licence_id: str, manual: IDEAssignments | None) -> dict:
    """Prefer detected selections; preserve manual records as fallback without overwriting them."""
    profiles = {row["profile"]: row for row in scan["profiles"]}
    installed = [
        profiles[app["profile"]] | {"display_name": app["display_name"], "version": app["version"]}
        for app in scan["installations"]
    ]
    matched = [row for row in installed if row["licence_id"] == licence_id]
    # A generic manual product name is superseded by versioned detected selections.
    # Custom version names can still describe profiles without a readable selection.
    detected_names = {
        name_key(row[key])
        for row in installed
        if row["status"] in ("detected", "unmonitored")
        for key in ("ide", "display_name", "profile")
    }
    fallback = []
    hidden_manual = []
    for name in manual.ides if manual else []:
        if name_key(name) in detected_names:
            continue
        # A manual fallback is visible only when it identifies an installed product/version.
        matches = [
            app["display_name"]
            for app in scan["installations"]
            if name_key(name)
            in {
                name_key(app["ide"]),
                name_key(app["display_name"]),
                name_key(app["profile"]),
                name_key(profiles[app["profile"]]["display_name"]),
            }
        ]
        for display_name in matches:
            if display_name not in fallback:
                fallback.append(display_name)
        if not matches:
            hidden_manual.append(name)
    overridden = (
        [name for name in manual.ides if name_key(name) in detected_names] if manual else []
    )
    detected = [row["display_name"] for row in matched]
    return {
        "ides": detected + fallback,
        "detected_ides": detected,
        "detected_profiles": matched,
        "manual_ides": fallback,
        "hidden_manual_ides": hidden_manual,
        "overridden_manual_ides": overridden,
        "manual_confirmed_at": manual.confirmed_at.isoformat() if manual else None,
        "manual_empty": manual is not None and not manual.ides,
        "checked_at": scan["checked_at"],
        "message": scan["message"],
        "unresolved_profiles": [row for row in installed if row["status"] != "detected"],
        "old_profiles": [
            row
            for row in scan["profiles"]
            if not row["installed"]
            and (row["licence_id"] == licence_id or row["status"] != "detected")
        ],
    }
