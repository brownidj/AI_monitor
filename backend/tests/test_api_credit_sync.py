import asyncio
import json
import shutil
import subprocess
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from test_api_credit import BALANCE, PATH, spending
from test_backend import HEADERS, settings
from test_overview import NOW

from app.collectors.openai_costs import CollectorError
from app.collectors.openai_credit import BILLING_URL, READ_BALANCE_JS, parse_balance
from app.main import create_app

SYNC = "/v1/openai/credit-sync"


def browser_payload(amount="-$0.03", **changes):
    return json.dumps({"amount": amount, "organization": "Personal", "url": BILLING_URL} | changes)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("-$0.03", "-0.03"),
        ("$-0.03", "-0.03"),
        ("−US$0.03", "-0.03"),
        ("$0.00", "0.00"),
        ("US$1,234.56", "1234.56"),
        ("USD 20.00", "20.00"),
    ],
)
def test_billing_balance_parser_preserves_actual_signed_value(text, expected):
    value = parse_balance(browser_payload(text), "Personal", NOW)
    assert value.balance == Decimal(expected)
    assert value.source == "safari_billing"


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "https://example.com/settings/organization/billing/overview"},
        {"url": BILLING_URL.replace("https:", "http:")},
        {"url": BILLING_URL.replace("overview", "history")},
        {"organization": "Other"},
        {"amount": "AU$12.00"},
        {"amount": "--$0.03"},
        {"amount": "$NaN"},
        {"amount": "$1,23.00"},
    ],
)
def test_billing_parser_rejects_wrong_page_organization_and_invalid_money(changes):
    with pytest.raises(CollectorError):
        parse_balance(browser_payload(**changes), "Personal", NOW)


def test_browser_extraction_does_not_confuse_budget_and_credit():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the page extraction script")
    fixture = r"""
        global.location = {origin: 'https://platform.openai.com',
            pathname: '/settings/organization/billing/overview', href: BILLING_URL};
        let body = 'Monthly budget remaining\n$120.00\nAPI credit balance\n-$0.03\nBuy credits';
        global.document = {readyState: 'complete', body: {get innerText() { return body; }},
            querySelectorAll: () => [{innerText: 'P\nPersonal\nOrganization'}]};
        const read = () => READ_BALANCE_JS;
        if (JSON.parse(read()).amount !== '-$0.03') throw Error('Wrong balance');
        body = 'Monthly budget remaining\n$120.00';
        if (read() !== '') throw Error('Used budget as credit');
        body = 'API credit balance\n$0.00\nAPI credit balance\n$10.00';
        if (read() !== '') throw Error('Accepted ambiguous balance');
        body = 'API credit balance\n$0.00';
        location.origin = 'https://example.com';
        if (read() !== '') throw Error('Accepted wrong origin');
    """.replace("BILLING_URL", json.dumps(BILLING_URL)).replace("READ_BALANCE_JS", READ_BALANCE_JS)
    subprocess.run([node, "-e", fixture], check=True, capture_output=True, timeout=10)


def test_automatic_polling_preserves_last_good_balance_and_manual_override(tmp_path, monkeypatch):
    current = NOW
    calls = []
    failing = False

    async def probe(organization, now):
        calls.append((organization, now))
        if failing:
            raise CollectorError("Sign in again in Safari.")
        return parse_balance(browser_payload(), organization, now)

    monkeypatch.setattr("app.overview.collect_credit", probe)
    config = settings(tmp_path)
    app = create_app(config, clock=lambda: current)
    with TestClient(app) as client:
        service = app.state.monitor
        assert client.get(SYNC, headers=HEADERS).json()["enabled"] is False
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert not calls
        assert (
            client.put(
                SYNC, headers=HEADERS, json={"enabled": True, "organization": " Personal "}
            ).status_code
            == 200
        )
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert calls == [("Personal", NOW)]
        card = spending(client)
        assert card["available_credit"]["balance"] == "-0.03"
        assert card["available_credit"]["data_status"] == "current"
        assert card["available_credit"]["source"] == "safari_billing"
        assert service.store.state(service.scope).last_success_at is None
        failing = True
        current += timedelta(minutes=5)
        client.post("/v1/overview/refresh", headers=HEADERS)
        card = spending(client)
        assert card["available_credit"]["balance"] == "-0.03"
        assert card["available_credit"]["observed_at"] == NOW.isoformat()
        assert card["available_credit"]["data_status"] == "stale"
        assert card["credit_sync"]["error"] == "Sign in again in Safari."
        client.put(PATH, headers=HEADERS, json=BALANCE | {"balance": "-0.01"})
        assert client.get(SYNC, headers=HEADERS).json()["enabled"] is False
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert len(calls) == 2
        assert spending(client)["available_credit"]["balance"] == "-0.01"
    with TestClient(create_app(config, clock=lambda: current)) as client:
        assert client.get(SYNC, headers=HEADERS).json() == {
            "enabled": False,
            "organization": "Personal",
            "browser": "safari",
        }


def test_automatic_settings_are_authenticated_and_require_an_organization(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get(SYNC).status_code == 401
        assert client.put(SYNC, json={"enabled": True}).status_code == 401
        assert client.put(SYNC, headers=HEADERS, json={"enabled": True}).status_code == 422


def test_cancelling_browser_collection_stops_the_process(monkeypatch):
    from app.collectors.openai_credit import collect_credit

    entered = asyncio.Event()

    class Process:
        returncode = None
        killed = False

        async def communicate(self):
            entered.set()
            await asyncio.Event().wait()

        def kill(self):
            self.killed = True

        async def wait(self):
            self.returncode = -9

    process = Process()

    async def spawn(*args, **kwargs):
        return process

    monkeypatch.setattr("app.collectors.openai_credit.sys.platform", "darwin")
    monkeypatch.setattr("app.collectors.openai_credit.asyncio.create_subprocess_exec", spawn)

    async def run():
        task = asyncio.create_task(collect_credit("Personal", NOW))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert process.killed


@pytest.mark.parametrize(
    "stdout,stderr,code,expected",
    [
        ("missing", "", 0, "signed-in"),
        ("ambiguous", "", 0, "only one"),
        ("busy", "", 0, "being edited"),
        ("", "Not authorized (-1743)", 1, "Automation"),
        ("", "Allow JavaScript from Apple Events", 1, "Develop"),
        ("", "Private page details must not appear", 1, "could not read"),
    ],
)
def test_safari_failures_report_actionable_safe_errors(monkeypatch, stdout, stderr, code, expected):
    from app.collectors.openai_credit import collect_credit

    class Process:
        returncode = code

        async def communicate(self):
            return stdout.encode(), stderr.encode()

    async def spawn(*args, **kwargs):
        return Process()

    monkeypatch.setattr("app.collectors.openai_credit.sys.platform", "darwin")
    monkeypatch.setattr("app.collectors.openai_credit.asyncio.create_subprocess_exec", spawn)
    with pytest.raises(CollectorError, match=expected):
        asyncio.run(collect_credit("Personal", NOW))
