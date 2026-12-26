import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_central import NOW, parse_quota, quota
from test_jetbrains import NOW as OBSERVED
from test_jetbrains import ZONE, snapshot, stores
from test_monitoring import Notifier

from app.collectors.jetbrains_usage import CentralUsage
from app.collectors.openai_costs import CollectorError
from app.jetbrains import credit_warning, summarize
from app.main import create_app
from app.monitoring_storage import MonitoringStore
from app.notifications import MacNotifier


@pytest.mark.parametrize(
    "remaining,severity,title",
    [
        ("25.01", None, None),
        ("25", "warning", "running low"),
        ("10", "warning", "running low"),
        ("5", "urgent", "critically low"),
        ("0", "urgent", "exhausted"),
    ],
)
def test_warning_thresholds(remaining, severity, title):
    row = snapshot(remaining, licence_id="A", observed_at=NOW)
    warning = credit_warning(summarize([row], NOW, ZONE))
    if severity is None:
        assert warning is None
    else:
        assert warning["severity"] == severity
        assert title in warning["title"] and "A" in warning["title"]


def test_uncertain_balance_does_not_claim_current_exhaustion():
    row = parse_quota(quota("0"), "A", NOW)
    stale = credit_warning(summarize([row], NOW + timedelta(minutes=11), ZONE))
    assert stale["title"].startswith("Last recorded:")
    assert "Refresh to confirm" in stale["message"]
    reset_due = credit_warning(summarize([row], row.next_reset_at, ZONE))
    assert "Confirm renewed" in reset_due["title"]
    assert credit_warning(summarize([row], NOW - timedelta(hours=1), ZONE)) is None
    assert credit_warning(summarize([], NOW, ZONE)) is None


def test_native_dialog_mode_preserves_inbox_without_duplicate_system_banner(tmp_path):
    records, alerts = stores(tmp_path)
    records.put("jetbrains", snapshot("0"))
    alerts.evaluate_jetbrains(OBSERVED, ZONE)
    event = next(a for a in alerts.alerts("unconfigured") if a.kind == "jetbrains_low_credits")
    assert asyncio.run(MacNotifier(capacity_dialogs=True).submit(event)) == ("inbox_only", None)


def test_exhaustion_alert_escalates_after_five_percent_and_deduplicates(tmp_path):
    records, alerts = stores(tmp_path)
    row = snapshot("5")
    records.put("jetbrains", row)
    assert alerts.evaluate_jetbrains(OBSERVED, ZONE) == 1
    records.put("jetbrains", row.model_copy(update={"monthly_remaining": Decimal("0")}))
    assert alerts.evaluate_jetbrains(OBSERVED, ZONE) == 1
    exhausted = [a for a in alerts.alerts("unconfigured") if a.details["threshold_percent"] == "0"]
    assert len(exhausted) == 1
    assert exhausted[0].severity == "urgent" and "exhausted" in exhausted[0].title
    assert MonitoringStore(alerts.path).evaluate_jetbrains(OBSERVED, ZONE) == 0


def test_refresh_warns_per_licence_and_acknowledgement_does_not_hide_balance(tmp_path):
    readings = iter(["0.5", "0", "failed", "10"])
    now = NOW

    async def probe():
        nonlocal now
        now += timedelta(minutes=1)
        remaining = next(readings)
        if remaining == "failed":
            raise CollectorError("Central is offline")
        return CentralUsage(
            snapshots=[
                parse_quota(quota(remaining), "A", now),
                parse_quota(quota("10"), "B", now),
            ]
        )

    config = settings(tmp_path, MONITOR_CENTRAL_LICENCE_IDS=["A", "B"])
    with TestClient(
        create_app(config, central_probe=probe, clock=lambda: now, notifier=Notifier())
    ) as client:

        def cards():
            return {
                c["id"]: c for c in client.get("/v1/overview", headers=HEADERS).json()["cards"]
            }

        client.post("/v1/overview/refresh", headers=HEADERS)
        assert "critically low" in cards()["jetbrains:A"]["credit_warning"]["title"]
        assert cards()["jetbrains:B"]["credit_warning"] is None
        client.post("/v1/overview/refresh", headers=HEADERS)
        alerts = client.get("/v1/alerts", headers=HEADERS).json()
        assert len(alerts) == 2
        exhausted = next(a for a in alerts if a["details"]["threshold_percent"] == "0")
        client.patch(f"/v1/alerts/{exhausted['id']}/acknowledge", headers=HEADERS)
        assert "exhausted" in cards()["jetbrains:A"]["credit_warning"]["title"]
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert cards()["jetbrains:A"]["credit_warning"]["title"].startswith("Last recorded:")
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert cards()["jetbrains:A"]["credit_warning"] is None
