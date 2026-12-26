from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_overview import NOW

from app.main import create_app

PATH = "/v1/claude/account"
ACCOUNT = {
    "account": "Personal Claude",
    "plan": "Pro",
    "observed_at": NOW.isoformat(),
    "windows": [
        {
            "label": "Current session",
            "used_percent": 20,
            "resets_at": (NOW + timedelta(hours=4)).isoformat(),
        },
        {
            "label": "Weekly · all models",
            "used_percent": 75,
            "resets_at": (NOW + timedelta(days=3)).isoformat(),
        },
    ],
}


def overview(client):
    return client.get("/v1/overview", headers=HEADERS).json()


def claude(client):
    return next(card for card in overview(client)["cards"] if card["id"] == "claude")


def test_claude_replaces_small_pool_and_persists_independently_of_openai_key(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        ids = [card["id"] for card in overview(client)["cards"]]
        assert "free_small" not in ids
        assert ids.index("claude") == ids.index("free_large") + 1
        assert claude(client)["remaining_value"] is None
        assert claude(client)["data_status"] == "not_configured"
        assert client.put(PATH, headers=HEADERS, json=ACCOUNT).status_code == 200
        card = claude(client)
        assert card["remaining"] == "25%"
        assert card["used_percent"] == 75
        assert card["source"] == "manual"
        assert card["data_status"] == "current"
        assert overview(client)["recommendation"]["choice"]["route_id"] == "claude"
    config = settings(tmp_path, OPENAI_ADMIN_KEY="another-key")
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        assert client.get(PATH, headers=HEADERS).json()["account"] == "Personal Claude"
        assert claude(client)["remaining"] == "25%"
        assert client.delete(PATH, headers=HEADERS).status_code == 204
        assert claude(client)["remaining"] == "Unknown"


def test_reset_does_not_assume_replenishment_or_recommend_expired_capacity(tmp_path):
    config = settings(tmp_path)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=ACCOUNT)
    with TestClient(create_app(config, clock=lambda: NOW + timedelta(hours=4))) as client:
        card = claude(client)
        assert card["remaining_value"] is None
        assert card["remaining"] == "Unknown"
        assert card["data_status"] == "reset_due"
        assert len(card["windows"]) == 2
        assert overview(client)["recommendation"]["choice"] is None


def test_stale_and_account_only_observations(tmp_path):
    config = settings(tmp_path)
    weekly = ACCOUNT | {"windows": ACCOUNT["windows"][1:]}
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=weekly)
    with TestClient(create_app(config, clock=lambda: NOW + timedelta(hours=49))) as client:
        assert claude(client)["data_status"] == "stale"
        assert overview(client)["recommendation"]["choice"] is None
        client.put(PATH, headers=HEADERS, json=ACCOUNT | {"windows": []})
        assert claude(client)["remaining"] == "Unknown"
        assert claude(client)["used_percent"] is None


@pytest.mark.parametrize("used, remaining", [(0, "100%"), (100, "0%")])
def test_zero_and_exhausted_usage_are_preserved(tmp_path, used, remaining):
    value = ACCOUNT | {"windows": [ACCOUNT["windows"][0] | {"used_percent": used}]}
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert client.put(PATH, headers=HEADERS, json=value).status_code == 200
        assert claude(client)["remaining"] == remaining
        assert (overview(client)["recommendation"]["choice"] is None) == (used == 100)


@pytest.mark.parametrize(
    "changes",
    [
        {"account": "   "},
        {"plan": "Made-up plan"},
        {"observed_at": (NOW + timedelta(seconds=1)).isoformat()},
        {"observed_at": "2026-11-22T03:00:00"},
        {"windows": [ACCOUNT["windows"][0] | {"used_percent": 101}]},
        {"windows": [ACCOUNT["windows"][0] | {"used_percent": -1}]},
        {"windows": [ACCOUNT["windows"][0] | {"used_percent": "NaN"}]},
        {"windows": [ACCOUNT["windows"][0] | {"resets_at": NOW.isoformat()}]},
        {"windows": [ACCOUNT["windows"][0]] * 2},
        {"source": "live"},
    ],
)
def test_invalid_observations_do_not_overwrite_the_account(tmp_path, changes):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=ACCOUNT)
        assert client.put(PATH, headers=HEADERS, json=ACCOUNT | changes).status_code == 422
        assert claude(client)["remaining"] == "25%"


def test_account_requires_authentication(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert client.get(PATH).status_code == 401
        assert client.put(PATH, json=ACCOUNT).status_code == 401
        assert client.delete(PATH).status_code == 401
