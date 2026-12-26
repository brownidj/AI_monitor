from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_monitoring import report
from test_overview import NOW

from app.main import create_app

PATH = "/v1/openai/credit-balance"
BALANCE = {"balance": "0", "observed_at": NOW.isoformat()}


def spending(client):
    return next(
        card
        for card in client.get("/v1/overview", headers=HEADERS).json()["cards"]
        if card["id"] == "api_spending"
    )


def test_zero_credit_is_independent_of_120_budget_and_survives_restart(tmp_path):
    config = settings(tmp_path)
    app = create_app(config, clock=lambda: NOW)
    with TestClient(app) as client:
        monitor = app.state.monitor
        client.put(
            "/v1/monitor/settings",
            headers=HEADERS,
            json={"monthly_budget": "150", "budget_currency": "USD"},
        )
        monitor.store.complete_sync(monitor.scope, report("30", "USD", now=NOW), NOW, None)
        assert spending(client)["remaining_value"] == "120"
        assert spending(client)["available_credit"]["balance"] is None
        assert client.get(PATH, headers=HEADERS).json() is None
        assert client.put(PATH, headers=HEADERS, json=BALANCE).status_code == 200
        card = spending(client)
        assert card["remaining_value"] == "120"
        assert card["available_credit"] == {
            "balance": "0",
            "currency": "USD",
            "source": "manual",
            "observed_at": NOW.isoformat(),
            "data_status": "current",
        }
        # A later cost correction must not be subtracted from the manual balance.
        monitor.store.complete_sync(monitor.scope, report("40", "USD", now=NOW), NOW, None)
        assert spending(client)["available_credit"]["balance"] == "0"

    with TestClient(create_app(config, clock=lambda: NOW + timedelta(hours=49))) as client:
        assert client.get(PATH, headers=HEADERS).json()["balance"] == "0"
        assert spending(client)["available_credit"]["data_status"] == "stale"
        assert spending(client)["available_credit"]["observed_at"] == NOW.isoformat()
        assert client.delete(PATH, headers=HEADERS).status_code == 204
        assert spending(client)["available_credit"]["balance"] is None


def test_credit_is_scoped_to_credential_and_can_be_corrected(tmp_path):
    config = settings(tmp_path, OPENAI_ADMIN_KEY="first-key")
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put(PATH, headers=HEADERS, json=BALANCE)
        assert (
            client.put(PATH, headers=HEADERS, json=BALANCE | {"balance": "12.34567890"}).status_code
            == 200
        )
    with TestClient(
        create_app(settings(tmp_path, OPENAI_ADMIN_KEY="second-key"), clock=lambda: NOW)
    ) as client:
        assert spending(client)["available_credit"]["balance"] is None
        client.delete(PATH, headers=HEADERS)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        assert spending(client)["available_credit"]["balance"] == "12.34567890"


@pytest.mark.parametrize(
    "changes",
    [
        {"balance": "NaN"},
        {"balance": "Infinity"},
        {"currency": "AUD"},
        {"source": "live"},
        {"balance": "1.123456789"},
        {"observed_at": "2026-11-22T03:00:00"},
        {"observed_at": (NOW + timedelta(seconds=1)).isoformat()},
    ],
)
def test_credit_validation(tmp_path, changes):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert client.put(PATH, headers=HEADERS, json=BALANCE | changes).status_code == 422
        assert client.get(PATH, headers=HEADERS).json() is None


def test_credit_requires_authentication(tmp_path):
    with TestClient(create_app(settings(tmp_path), clock=lambda: NOW)) as client:
        assert client.get(PATH).status_code == 401
        assert client.put(PATH, json=BALANCE).status_code == 401
        assert client.delete(PATH).status_code == 401
