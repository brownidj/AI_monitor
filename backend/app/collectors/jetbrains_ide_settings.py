"""Read saved AI licence selectors from versioned JetBrains IDE profiles.

Only options/other.xml and two allowlisted component/option pairs are used.
No product activation files, credentials, sessions, projects or logs are read.
These are saved selections, not evidence of running IDEs or active billing.
"""

import re
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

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


def scan_ide_settings(root: Path, known_licences: set[str], now: datetime) -> dict:
    profiles = []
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
                "status": status,
                "licence_id": identity if status == "detected" else None,
                "settings_updated_at": updated,
                "reason": error
                or ("Selected AI licence is not monitored." if status == "unmonitored" else ""),
            }
        )
    if not profiles and not message:
        message = "No supported JetBrains IDE profiles found."
    return {"checked_at": now.isoformat(), "profiles": profiles, "message": message}


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def ide_usage(scan: dict, licence_id: str, manual: IDEAssignments | None) -> dict:
    """Prefer detected selections; preserve manual records as fallback without overwriting them."""
    matched = [row for row in scan["profiles"] if row["licence_id"] == licence_id]
    # A generic manual product name is superseded by versioned detected selections.
    # Custom version names can still describe profiles without a readable selection.
    detected_names = {
        name_key(row[key])
        for row in scan["profiles"]
        if row["status"] in ("detected", "unmonitored")
        for key in ("ide", "display_name", "profile")
    }
    fallback = (
        [name for name in manual.ides if name_key(name) not in detected_names] if manual else []
    )
    overridden = (
        [name for name in manual.ides if name_key(name) in detected_names] if manual else []
    )
    detected = [row["display_name"] for row in matched]
    return {
        "ides": detected + fallback,
        "detected_ides": detected,
        "detected_profiles": matched,
        "manual_ides": fallback,
        "overridden_manual_ides": overridden,
        "manual_confirmed_at": manual.confirmed_at.isoformat() if manual else None,
        "manual_empty": manual is not None and not manual.ides,
        "checked_at": scan["checked_at"],
        "message": scan["message"],
        "unresolved_profiles": [row for row in scan["profiles"] if row["status"] != "detected"],
    }
