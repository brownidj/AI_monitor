import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from test_api_credit import spending
from test_api_credit_sync import browser_payload as credit_payload
from test_backend import HEADERS, settings
from test_claude import ACCOUNT, claude
from test_claude_sync import browser_payload as claude_payload
from test_overview import NOW

from app.collectors.in_app_browser import browser_request
from app.collectors.openai_costs import CollectorError
from app.main import create_app


async def respond(directory, provider="claude", **changes):
    while not list((directory / "requests").glob("*.json")):
        await asyncio.sleep(0.01)
    request = next((directory / "requests").glob("*.json"))
    job = json.loads(request.read_text())
    assert request.stat().st_mode & 0o777 == 0o600
    assert directory.stat().st_mode & 0o777 == 0o700
    reply = {"id": job["id"], "provider": provider, "payload": "verified-reading"} | changes
    (directory / "responses" / request.name).write_text(json.dumps(reply))


def test_private_browser_bridge_validates_replies_and_cleans_up(tmp_path):
    async def run():
        task = asyncio.create_task(browser_request(tmp_path, "claude"))
        await respond(tmp_path)
        assert await task == "verified-reading"

    asyncio.run(run())
    assert list((tmp_path / "requests").iterdir()) == []
    assert list((tmp_path / "responses").iterdir()) == []


@pytest.mark.parametrize("changes", [{"id": "wrong"}, {"provider": "openai"}, {"payload": ""}])
def test_browser_bridge_rejects_mismatched_or_empty_responses(tmp_path, changes):
    async def run():
        task = asyncio.create_task(browser_request(tmp_path, "claude"))
        await respond(tmp_path, **changes)
        with pytest.raises(CollectorError):
            await task

    asyncio.run(run())


def test_timed_out_and_cancelled_browser_requests_do_not_leave_jobs(tmp_path):
    async def run():
        with pytest.raises(CollectorError, match="did not respond"):
            await browser_request(tmp_path, "claude", timeout=0.01)
        task = asyncio.create_task(browser_request(tmp_path, "claude"))
        while not list((tmp_path / "requests").glob("*.json")):
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert list((tmp_path / "requests").iterdir()) == []


def test_in_app_collection_uses_the_native_bridge_without_safari_and_keeps_fallback(
    tmp_path, monkeypatch
):
    calls = []
    failing = False

    async def bridge(directory, provider):
        calls.append(provider)
        if failing:
            raise CollectorError("Sign in using Account browsers.")
        return claude_payload() if provider == "claude" else credit_payload()

    async def no_safari(*args):
        raise AssertionError("Safari should not be used by in-app monitoring")

    monkeypatch.setattr("app.overview.browser_request", bridge)
    monkeypatch.setattr("app.overview.collect_claude", no_safari)
    monkeypatch.setattr("app.overview.collect_credit", no_safari)
    config = settings(tmp_path)
    with TestClient(create_app(config, clock=lambda: NOW)) as client:
        client.put("/v1/claude/account", headers=HEADERS, json=ACCOUNT)
        client.put(
            "/v1/claude/sync",
            headers=HEADERS,
            json={
                "enabled": True,
                "account": "Personal Claude",
                "browser": "in_app",
            },
        )
        client.put(
            "/v1/openai/credit-sync",
            headers=HEADERS,
            json={
                "enabled": True,
                "organization": "Personal",
                "browser": "in_app",
            },
        )
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert set(calls) == {"claude", "openai"}
        assert claude(client)["usage_source"] == "in_app_browser"
        assert claude(client)["remaining"] == "100%"
        assert spending(client)["available_credit"]["source"] == "in_app_browser"
        assert spending(client)["available_credit"]["balance"] == "-0.03"
        failing = True
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert claude(client)["manual_fallback"] is True
        assert claude(client)["remaining"] == "25%"
        assert spending(client)["available_credit"]["data_status"] == "stale"
        assert spending(client)["available_credit"]["balance"] == "-0.03"
        # A browser switch cannot relabel a previous reading as a new browser session.
        client.put(
            "/v1/claude/sync",
            headers=HEADERS,
            json={
                "enabled": True,
                "account": "Other",
                "browser": "safari",
            },
        )
        assert claude(client)["remaining"] == "Unknown"


def test_opening_browser_is_authenticated_and_cannot_execute_arbitrary_scripts(
    tmp_path, monkeypatch
):
    calls = []

    async def open_browser(directory, provider, action, timeout):
        calls.append((provider, action))
        return "opened"

    monkeypatch.setattr("app.main.browser_request", open_browser)
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.post("/v1/browser/open", json={"provider": "claude"}).status_code == 401
        assert (
            client.post(
                "/v1/browser/open", headers=HEADERS, json={"provider": "claude"}
            ).status_code
            == 200
        )
        assert calls == [("claude", "open")]
        assert (
            client.post(
                "/v1/browser/open", headers=HEADERS, json={"provider": "unknown"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/browser/open",
                headers=HEADERS,
                json={"provider": "claude", "script": "arbitrary"},
            ).status_code
            == 422
        )
