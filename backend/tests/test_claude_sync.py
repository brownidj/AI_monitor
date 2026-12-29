import asyncio
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_backend import HEADERS, settings
from test_claude import ACCOUNT, PATH, claude
from test_overview import NOW

from app.collectors.claude_usage import READ_USAGE_JS, collect_claude, parse_reset, parse_usage
from app.collectors.openai_costs import CollectorError
from app.main import create_app

SYNC = "/v1/claude/sync"


def browser_payload(now=NOW, **changes):
    value = {
        "url": "https://claude.ai/new#settings/usage",
        "account_labels": ["P", "Personal Claude", "Pro"],
        "plan": "Pro",
        "sampled_at": now.isoformat(),
        "timezone": "Australia/Brisbane",
        "windows": [
            {
                "label": "Current session",
                "used_percent": 0,
                "reset_text": "Starts with your first message",
            },
            {
                "label": "Weekly · all models",
                "used_percent": 0,
                "reset_text": "Resets Thursday 12:00 PM",
            },
        ],
    }
    return json.dumps(value | changes)


def test_observed_usage_layout_handles_an_unstarted_session_and_local_weekly_reset():
    usage = parse_usage(browser_payload(), "Personal Claude", NOW)
    assert usage.windows[0].used_percent == 0
    assert usage.windows[0].not_started is True
    assert usage.windows[0].resets_at is None
    assert usage.windows[1].resets_at == datetime(2026, 11, 26, 2, tzinfo=UTC)
    assert usage.observed_at == NOW
    assert parse_reset("Resets in 3 hr 25 min", NOW, "Australia/Brisbane") == NOW + timedelta(
        minutes=205
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "https://example.com/new#settings/usage"},
        {"url": "http://claude.ai/settings/usage"},
        {"url": "https://claude.ai/new#settings/billing"},
        {"account_labels": ["Someone else", "Pro"]},
        {"account_labels": "P Personal Claude Pro"},
        {"sampled_at": (NOW - timedelta(minutes=3)).isoformat()},
        {"sampled_at": "2026-11-22T03:00:00"},
        {"timezone": "Unsupported/Timezone"},
        {"windows": []},
        {
            "windows": [
                {
                    "label": "Current session",
                    "used_percent": 10,
                    "reset_text": "Starts with your first message",
                }
            ]
        },
        {
            "windows": [
                {
                    "label": "Weekly · all models",
                    "used_percent": 200,
                    "reset_text": "Resets in 9 days",
                }
            ]
        },
    ],
)
def test_invalid_or_mismatched_page_data_is_not_accepted(changes):
    with pytest.raises(CollectorError):
        parse_usage(browser_payload(**changes), "Personal Claude", NOW)


def test_rendered_meter_extraction_uses_accessible_labels_and_ignores_purchase_numbers():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the browser extraction fixture")
    fixture = r"""
        global.location = {origin:'https://claude.ai', pathname:'/new',
            hash:'#settings/usage', href:'https://claude.ai/new#settings/usage'};
        const labels = new Map();
        function meter(label, value, reset) {
            const id = 'label-' + labels.size;
            labels.set(id, {innerText:label});
            const attrs = {'aria-labelledby':id, 'aria-valuenow':String(value),
                'aria-valuemax':'100','aria-valuetext':value+'% used'};
            const result = {getAttribute:k=>attrs[k] ?? null,
                hasAttribute:k=>k in attrs};
            const card = {innerText:label+'\n2x\n'+reset+'\n0%',
                querySelectorAll:()=>[result],parentElement:null};
            result.parentElement={innerText:'',querySelectorAll:()=>[result],parentElement:card};
            result.attrs=attrs;
            return result;
        }
        let bars = [meter('Current session',0,'Starts with your first message'),
            meter('This week',0,'Resets Thursday 12:00 PM')];
        let menus = [{innerText:'P\nPersonal Claude\nPro'}];
        global.document = {readyState:'complete',getElementById:id=>labels.get(id),
            querySelectorAll:s=>s.includes('user-menu-button')?menus:bars,
            body:{innerText:'Buy 999 credits; 100% promotion; 2x usage'}};
        const read = () => READ_SCRIPT;
        let value=JSON.parse(read());
        if (value.windows.length!==2 || value.windows.some(w=>w.used_percent!==0))
            throw Error('Read unrelated numbers');
        bars[0].attrs['aria-valuenow']='100'; bars[0].attrs['aria-valuetext']='100% used';
        if(JSON.parse(read()).windows[0].used_percent!==100) throw Error('Lost exhaustion');
        bars[0].attrs['aria-valuetext']='0% used';
        if(read()!=='') throw Error('Accepted conflicting percentages');
        bars[0].attrs['aria-valuenow']='0';
        menus.push({innerText:'Someone else\nPro'});
        if(read()!=='') throw Error('Accepted multiple accounts');
        menus.pop(); location.origin='https://example.com';
        if(read()!=='') throw Error('Accepted wrong origin');
    """.replace("READ_SCRIPT", READ_USAGE_JS)
    subprocess.run([node, "-e", fixture], check=True, capture_output=True, timeout=10)


def test_automatic_polling_preserves_manual_fallback_and_failed_snapshot(tmp_path, monkeypatch):
    current = NOW
    calls = []
    failing = False

    async def probe(account, now):
        calls.append((account, now))
        if failing:
            raise CollectorError("Sign in again in Safari.")
        return parse_usage(browser_payload(now), account, now)

    monkeypatch.setattr("app.overview.collect_claude", probe)
    config = settings(tmp_path)
    with TestClient(create_app(config, clock=lambda: current)) as client:
        client.put(PATH, headers=HEADERS, json=ACCOUNT)
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert not calls
        client.put(SYNC, headers=HEADERS, json={"enabled": True, "account": " Personal Claude "})
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert claude(client)["remaining"] == "100%"
        assert claude(client)["usage_source"] == "safari_usage"
        assert client.get(PATH, headers=HEADERS).json()["account"] == "Personal Claude"
        assert claude(client)["manual_account"]["windows"][1]["used_percent"] == 75
        failing = True
        current += timedelta(minutes=5)
        client.post("/v1/overview/refresh", headers=HEADERS)
        card = claude(client)
        assert card["remaining"] == "25%"
        assert card["manual_fallback"] is True
        assert card["source"] == "manual"
        assert card["sync"]["error"] == "Sign in again in Safari."
        assert datetime.fromisoformat(card["sync"]["last_success"]) == NOW
        # A different configured account must not inherit either previous reading.
        client.put(SYNC, headers=HEADERS, json={"enabled": True, "account": "Other"})
        assert claude(client)["remaining"] == "Unknown"
        client.put(PATH, headers=HEADERS, json=ACCOUNT)
        assert client.get(SYNC, headers=HEADERS).json()["enabled"] is False
        before = len(calls)
        client.post("/v1/overview/refresh", headers=HEADERS)
        assert len(calls) == before
    with TestClient(create_app(config, clock=lambda: current)) as client:
        assert claude(client)["remaining"] == "25%"


def test_failed_automatic_reading_keeps_its_original_timestamp_and_becomes_stale(
    tmp_path, monkeypatch
):
    current = NOW

    async def probe(account, now):
        if current > NOW:
            raise CollectorError("Page unavailable.")
        return parse_usage(browser_payload(now), account, now)

    monkeypatch.setattr("app.overview.collect_claude", probe)
    config = settings(tmp_path)
    with TestClient(create_app(config, clock=lambda: current)) as client:
        client.put(SYNC, headers=HEADERS, json={"enabled": True, "account": "Personal Claude"})
        client.post("/v1/overview/refresh", headers=HEADERS)
        current += timedelta(minutes=5)
        client.post("/v1/overview/refresh", headers=HEADERS)
        card = claude(client)
        assert card["remaining"] == "100%"
        assert card["data_status"] == "stale"
        assert datetime.fromisoformat(card["last_updated"]) == NOW
        assert card["manual_fallback"] is False


def test_automatic_connection_requires_authentication_and_an_account_name(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get(SYNC).status_code == 401
        assert client.put(SYNC, json={"enabled": True}).status_code == 401
        assert client.put(SYNC, headers=HEADERS, json={"enabled": True}).status_code == 422


def test_cancelling_safari_collection_stops_the_process(monkeypatch):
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

    monkeypatch.setattr("app.collectors.claude_usage.sys.platform", "darwin")
    monkeypatch.setattr("app.collectors.claude_usage.asyncio.create_subprocess_exec", spawn)

    async def run():
        task = asyncio.create_task(collect_claude("Personal Claude", NOW))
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
        ("", "Private details must not appear", 1, "could not read"),
    ],
)
def test_safari_errors_are_actionable_and_do_not_expose_raw_details(
    monkeypatch, stdout, stderr, code, expected
):
    class Process:
        returncode = code

        async def communicate(self):
            return stdout.encode(), stderr.encode()

    async def spawn(*args, **kwargs):
        return Process()

    monkeypatch.setattr("app.collectors.claude_usage.sys.platform", "darwin")
    monkeypatch.setattr("app.collectors.claude_usage.asyncio.create_subprocess_exec", spawn)
    with pytest.raises(CollectorError, match=expected):
        asyncio.run(collect_claude("Personal Claude", NOW))
