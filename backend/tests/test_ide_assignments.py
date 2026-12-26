from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_overview import NOW

from app.main import create_app
from app.models import JetBrainsLicence, JetBrainsSnapshot
from app.storage import Store

PATH = "/v1/jetbrains/ide-assignments"
FIRST = "V77PXJQ7DS"
SECOND = "SECOND-LICENCE"
ASSIGNMENT = {
    "licence_id": FIRST,
    "ides": ["PyCharm", "IntelliJ IDEA"],
    "confirmed_at": NOW.isoformat(),
}


def get(client, identity=FIRST):
    return client.get(PATH, headers=HEADERS, params={"licence_id": identity})


def summaries(client):
    return {
        row["licence_id"]: row
        for row in client.get("/v1/jetbrains/summary", headers=HEADERS).json()["licences"]
    }


def cards(client):
    return {
        row["licence_id"]: row
        for row in client.get("/v1/overview", headers=HEADERS).json()["cards"]
        if row["id"].startswith("jetbrains:")
    }


def test_assignments_are_per_licence_and_persist_without_changing_preference_or_quota(tmp_path):
    config = settings(tmp_path)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        store = Store(config.database_path)
        store.put("jetbrains_licence", JetBrainsLicence(id=SECOND))
        baseline = client.get("/v1/jetbrains/settings", headers=HEADERS).json()
        assert get(client).json() is None
        assert summaries(client)[FIRST]["ide_assignments"] is None
        assert cards(client)[FIRST]["ide_assignments"] is None
        assert client.put(PATH, headers=HEADERS, json=ASSIGNMENT).status_code == 200
        other = ASSIGNMENT | {"licence_id": SECOND, "ides": ["CLion", "PyCharm 2026.3"]}
        assert client.put(PATH, headers=HEADERS, json=other).status_code == 200
        assert cards(client)[FIRST]["ide_assignments"]["ides"] == ASSIGNMENT["ides"]
        assert summaries(client)[SECOND]["ide_assignments"]["ides"] == other["ides"]
        assert summaries(client)[FIRST]["pycharm_selected"] == "unknown"
        assert client.get("/v1/jetbrains/settings", headers=HEADERS).json() == baseline
        # A new collector observation must leave manual assignments intact.
        store.put(
            "jetbrains",
            JetBrainsSnapshot(
                licence_id=FIRST,
                monthly_allocation="10",
                monthly_remaining="8",
                observed_at=NOW,
                source="central_cli",
            ),
        )
        assert cards(client)[FIRST]["ide_assignments"]["ides"] == ASSIGNMENT["ides"]
        assert cards(client)[FIRST]["remaining"] == "8 / 10 credits"
    with TestClient(create_app(config, clock=lambda: NOW + timedelta(hours=1))) as client:
        saved = get(client).json()
        assert datetime.fromisoformat(saved["confirmed_at"]) == NOW
        assert saved == ASSIGNMENT | {"source": "manual", "confirmed_at": saved["confirmed_at"]}
        assert get(client, SECOND).json()["ides"] == other["ides"]
        assert cards(client)[FIRST]["ide_assignments"] == saved


def test_confirmed_empty_differs_from_unknown_and_updates_are_isolated(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        response = client.put(PATH, headers=HEADERS, json=ASSIGNMENT | {"ides": []})
        assert response.status_code == 200
        assert get(client).json()["ides"] == []
        confirmed_at = cards(client)[FIRST]["ide_assignments"]["confirmed_at"]
        assert datetime.fromisoformat(confirmed_at) == NOW
        assert client.delete(PATH, headers=HEADERS, params={"licence_id": FIRST}).status_code == 204
        assert get(client).json() is None
        assert cards(client)[FIRST]["ide_assignments"] is None
        # Clearing an already unknown assignment is harmless.
        assert client.delete(PATH, headers=HEADERS, params={"licence_id": FIRST}).status_code == 204


def test_assignment_normalizes_names_without_losing_custom_ide_versions(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        response = client.put(
            PATH,
            headers=HEADERS,
            json=ASSIGNMENT | {"ides": [" PyCharm ", "pycharm", "PyCharm 2026.3", "IntelliJ IDEA"]},
        )
        assert response.status_code == 200
        assert response.json()["ides"] == ["PyCharm", "PyCharm 2026.3", "IntelliJ IDEA"]
        assert response.json()["source"] == "manual"


@pytest.mark.parametrize(
    "changes",
    [
        {"licence_id": " "},
        {"ides": [" "]},
        {"ides": ["x" * 121]},
        {"ides": ["PyCharm"] * 21},
        {"ides": None},
        {"confirmed_at": "2026-11-22T03:00:00"},
        {"confirmed_at": (NOW + timedelta(seconds=1)).isoformat()},
        {"source": "automatic"},
    ],
)
def test_invalid_assignments_preserve_previous_values(tmp_path, changes):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=ASSIGNMENT)
        assert client.put(PATH, headers=HEADERS, json=ASSIGNMENT | changes).status_code == 422
        assert get(client).json()["ides"] == ASSIGNMENT["ides"]


def test_unknown_licences_cannot_create_orphan_assignments(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert get(client, "unknown").status_code == 404
        assert (
            client.put(
                PATH, headers=HEADERS, json=ASSIGNMENT | {"licence_id": "unknown"}
            ).status_code
            == 404
        )
        assert (
            client.delete(PATH, headers=HEADERS, params={"licence_id": "unknown"}).status_code
            == 404
        )


def test_assignment_endpoints_require_authentication(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert client.get(PATH, params={"licence_id": FIRST}).status_code == 401
        assert client.put(PATH, json=ASSIGNMENT).status_code == 401
        assert client.delete(PATH, params={"licence_id": FIRST}).status_code == 401
