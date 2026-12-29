"""Read labelled Claude Usage meters through the user's existing Safari session."""

import asyncio
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ..claude import ClaudeAccount, ClaudeWindow
from .openai_costs import CollectorError
from .openai_credit import script_literal

USAGE_URL = "https://claude.ai/settings/usage"

# Only rendered meter labels, values, reset text and the account menu are read.
# No network endpoints, cookies, browser storage, tokens or conversation contents.
READ_USAGE_JS = r"""(() => {
    if (location.origin !== 'https://claude.ai' || document.readyState !== 'complete' ||
        !(location.pathname.replace(/\/$/, '') === '/settings/usage' ||
          location.hash === '#settings/usage')) return '';
    const menus = document.querySelectorAll('button[data-testid="user-menu-button"]');
    if (menus.length !== 1) return '';
    const accountLabels = menus[0].innerText.split('\n').map(s => s.trim()).filter(Boolean);
    const names = new Map([
        ['Current session', 'Current session'], ['This week', 'Weekly · all models'],
        ['All models', 'Weekly · all models'], ['Sonnet only', 'Weekly · Sonnet']
    ]);
    const windows = [];
    const meterSelector = '[role=meter],[role=progressbar],progress,meter';
    for (const meter of document.querySelectorAll(meterSelector)) {
        const label = (meter.getAttribute('aria-label') ||
            (meter.getAttribute('aria-labelledby') || '').split(/\s+/).map(id =>
                document.getElementById(id)?.innerText || '').join(' ')).trim();
        if (label === 'Usage credits') continue;
        if (!names.has(label)) return '';
        const value = Number(meter.getAttribute('aria-valuenow'));
        const max = meter.getAttribute('aria-valuemax');
        const valueText = meter.getAttribute('aria-valuetext') || '';
        const match = /^(\d+(?:\.\d+)?)% used$/.exec(valueText);
        if (!meter.hasAttribute('aria-valuenow') || !Number.isFinite(value) ||
            value < 0 || value > 100 || max !== '100' || !match ||
            Math.abs(Number(match[1]) - value) > 0.01) return '';
        let reset = null;
        for (let parent = meter.parentElement, depth = 0; parent && depth < 7;
             parent = parent.parentElement, depth++) {
            if (parent.querySelectorAll(meterSelector).length !== 1) break;
            const lines = parent.innerText.split('\n').map(s => s.trim()).filter(Boolean);
            if (!lines.includes(label)) continue;
            const candidates = lines.filter(s => /^Resets\b/.test(s) ||
                s === 'Starts with your first message');
            if (candidates.length === 1) { reset = candidates[0]; break; }
        }
        if (!reset) return '';
        windows.push({label: names.get(label), used_percent: value, reset_text: reset});
    }
    const labels = windows.map(w => w.label);
    if (!labels.includes('Current session') || !labels.includes('Weekly · all models') ||
        new Set(labels).size !== labels.length) return '';
    const plans = ['Pro', 'Max', 'Max 5x', 'Max 20x', 'Team', 'Enterprise'];
    return JSON.stringify({url: location.href, account_labels: accountLabels,
        plan: accountLabels.find(s => plans.includes(s)) || 'Not specified',
        sampled_at: new Date().toISOString(),
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        windows});
})()"""

MATCH_URL_JS = r"""location.origin === 'https://claude.ai' &&
    (location.pathname.replace(/\/$/, '') === '/settings/usage' ||
     location.hash === '#settings/usage')"""
BUSY_JS = r"""(() => {
    const active = document.activeElement;
    if (active?.matches('input,textarea,[contenteditable=true]') &&
        !(active.getAttribute('placeholder') === 'Search' && active.value === '')) return true;
    return [...document.querySelectorAll('[role=dialog],dialog[open]')].some(dialog => {
        const ids = (dialog.getAttribute('aria-labelledby') || '').split(/\s+/);
        return !ids.some(id => document.getElementById(id)?.innerText === 'Settings');
    });
})()"""
SCRIPT = (
    """
if application "Safari" is not running then return "closed"
tell application "Safari"
    set usageTabs to {}
    repeat with browserWindow in windows
        repeat with browserTab in tabs of browserWindow
            set tabURL to URL of browserTab
            if tabURL starts with "https://claude.ai/" then
                if tabURL contains "/settings/usage" or tabURL contains "#settings/usage" then
                    if (do JavaScript MATCH_SCRIPT in browserTab) then
                        set end of usageTabs to contents of browserTab
                    end if
                end if
            end if
        end repeat
    end repeat
    if (count of usageTabs) is 0 then return "missing"
    if (count of usageTabs) is not 1 then return "ambiguous"
    set usageTab to item 1 of usageTabs
    if (do JavaScript BUSY_SCRIPT in usageTab) then return "busy"
    set previousLoad to do JavaScript "String(performance.timeOrigin)" in usageTab
    do JavaScript "location.reload(); 'reloading'" in usageTab
    repeat 30 times
        delay 0.5
        try
            set currentLoad to do JavaScript "String(performance.timeOrigin)" in usageTab
            if currentLoad is not previousLoad then
                set resultJSON to do JavaScript READ_SCRIPT in usageTab
                if resultJSON is not "" then return resultJSON
            end if
        end try
    end repeat
    return "unreadable"
end tell
""".replace("MATCH_SCRIPT", script_literal(MATCH_URL_JS))
    .replace("BUSY_SCRIPT", script_literal(BUSY_JS))
    .replace("READ_SCRIPT", script_literal(READ_USAGE_JS))
)


def parse_reset(text: str, sampled: datetime, timezone: str) -> datetime | None:
    if text == "Starts with your first message":
        return None
    local = sampled.astimezone(ZoneInfo(timezone))
    relative = re.fullmatch(r"Resets in (.+)", text)
    if relative:
        units = re.findall(r"(\d+)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m)\b", relative[1])
        remainder = re.sub(r"\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m)\b", "", relative[1])
        if not units or remainder.strip(" ,"):
            raise ValueError("Unrecognized reset duration")
        minutes = sum(
            int(value) * (1440 if unit.startswith("d") else 60 if unit.startswith("h") else 1)
            for value, unit in units
        )
        return sampled + timedelta(minutes=minutes)
    weekly = re.fullmatch(
        r"Resets (Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
        r"Mon|Tue|Wed|Thu|Fri|Sat|Sun) "
        r"(\d{1,2}):(\d{2})\s*(AM|PM)",
        text,
        re.IGNORECASE,
    )
    if weekly:
        day, hour, minute, meridiem = weekly.groups()
        hour, minute = int(hour), int(minute)
        if not 1 <= hour <= 12 or not 0 <= minute <= 59:
            raise ValueError("Invalid reset time")
        weekday = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index(day[:3].lower())
        hour = hour % 12 + (12 if meridiem.upper() == "PM" else 0)
        reset = (local + timedelta(days=(weekday - local.weekday()) % 7)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if reset <= local:
            reset += timedelta(days=7)
        return reset.astimezone(UTC)
    raise ValueError("Unrecognized reset text")


def parse_usage(payload: str, expected_account: str, now: datetime) -> ClaudeAccount:
    try:
        value = json.loads(payload)
        url = urlsplit(value["url"])
        if (
            url.scheme != "https"
            or url.netloc != "claude.ai"
            or not (url.path.rstrip("/") == "/settings/usage" or url.fragment == "settings/usage")
        ):
            raise ValueError("Wrong page")
        if (
            not isinstance(value["account_labels"], list)
            or expected_account not in value["account_labels"]
        ):
            raise CollectorError(
                "The connected browser is showing a different Claude account. "
                "Check the configured account name."
            )
        sampled = datetime.fromisoformat(value["sampled_at"])
        if sampled.tzinfo is None or abs((sampled - now).total_seconds()) > 90:
            raise ValueError("Invalid observation time")
        windows = []
        for reading in value["windows"]:
            reset = parse_reset(reading["reset_text"], sampled, value["timezone"])
            if reset is not None and not sampled < reset <= sampled + timedelta(days=8):
                raise ValueError("Invalid reset horizon")
            windows.append(
                ClaudeWindow(
                    label=reading["label"],
                    used_percent=reading["used_percent"],
                    resets_at=reset,
                    not_started=reset is None,
                )
            )
        if not {"Current session", "Weekly · all models"}.issubset({w.label for w in windows}):
            raise ValueError("Missing windows")
        return ClaudeAccount(
            account=expected_account,
            plan=value["plan"],
            observed_at=sampled,
            windows=windows,
        )
    except CollectorError:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
        raise CollectorError(
            "Claude's Usage page did not contain verified allowance windows and reset times. "
            "Keep it signed in and try again, or use manual entry."
        ) from None


async def collect_claude(account: str, now: datetime) -> ClaudeAccount:
    if sys.platform != "darwin":
        raise CollectorError("Automatic Claude checks require Safari on this Mac.")
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript",
        "-e",
        SCRIPT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=25)
    except TimeoutError:
        raise CollectorError(
            "Safari did not respond. Check its Automation permission prompt."
        ) from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        error = stderr.decode(errors="replace")
        if "-1743" in error:
            raise CollectorError(
                "Allow AI Billing Monitor to control Safari in macOS "
                "Privacy & Security → Automation."
            )
        if "JavaScript" in error:
            raise CollectorError(
                "Enable Safari Develop → Allow JavaScript from Apple Events for automatic checks."
            )
        raise CollectorError(
            "Safari could not read the Claude Usage tab. Try again or use manual entry."
        )
    payload = stdout.decode(errors="replace").strip()
    if payload in ("closed", "missing"):
        raise CollectorError("Keep one signed-in Claude Settings → Usage tab open in Safari.")
    if payload == "ambiguous":
        raise CollectorError("Keep only one Claude Usage tab open in Safari.")
    if payload == "busy":
        raise CollectorError(
            "Claude settings are being edited or another dialog is open. Checks will retry."
        )
    return parse_usage(payload, account, now)
