"""Read the labelled balance in an existing, signed-in Safari billing tab.

No cookies, session tokens or private billing endpoints are accessed. Safari and
macOS enforce their normal JavaScript/Automation permissions.
"""

import asyncio
import json
import re
import sys
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, Field

from ..models import Model
from .openai_costs import CollectorError

BILLING_URL = "https://platform.openai.com/settings/organization/billing/overview"


class APICreditBalance(Model):
    # OpenAI can report a negative balance after delayed usage is processed.
    balance: Annotated[Decimal, Field(max_digits=20, decimal_places=8)]
    currency: Literal["USD"] = "USD"
    observed_at: AwareDatetime
    source: Literal["manual", "safari_billing", "in_app_browser"] = "manual"


class CreditSyncSettings(Model):
    enabled: bool = False
    organization: str = Field(default="", max_length=120)
    browser: Literal["safari", "in_app"] = "safari"


# Read only the exact labelled value and the organization switcher. Never accept
# an arbitrary dollar amount from the page (budgets and purchase buttons coexist).
READ_BALANCE_JS = r"""(() => {
    if (location.origin !== 'https://platform.openai.com' ||
        location.pathname.replace(/\/$/, '') !== '/settings/organization/billing/overview' ||
        document.readyState !== 'complete') return '';
    const text = document.body.innerText;
    const pattern = new RegExp('(?:^|\\n)API credit balance\\s*\\n?\\s*(' +
        '[−-]?\\s*(?:US\\$|USD|\\$)\\s*[−-]?\\s*' +
        '(?:\\d{1,3}(?:,\\d{3})+|\\d+)\\.\\d{2})(?=\\s*(?:\\n|$))', 'g');
    const matches = [...text.matchAll(pattern)];
    const organizations = [...document.querySelectorAll('button')].map(button => {
        const lines = button.innerText.split('\n').map(s => s.trim()).filter(Boolean);
        if (lines.at(-1) !== 'Organization' || lines.length < 2) return null;
        return lines.at(-2);
    }).filter(Boolean);
    if (matches.length !== 1 || organizations.length !== 1) return '';
    return JSON.stringify({
        amount: matches[0][1], organization: organizations[0], url: location.href
    });
})()"""


def script_literal(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


EDITING_JS = (
    "Boolean(document.querySelector('[role=dialog], dialog[open]') || "
    "document.activeElement?.matches('input,textarea,[contenteditable=true]'))"
)

SCRIPT = (
    """
if application "Safari" is not running then return "closed"
tell application "Safari"
    set billingTabs to {}
    repeat with browserWindow in windows
        repeat with browserTab in tabs of browserWindow
            set tabURL to URL of browserTab
            if tabURL is "BILLING_URL" or tabURL starts with "BILLING_URL?" ¬
                or tabURL is "BILLING_URL/" then
                set end of billingTabs to contents of browserTab
            end if
        end repeat
    end repeat
    if (count of billingTabs) is 0 then return "missing"
    if (count of billingTabs) is not 1 then return "ambiguous"
    set billingTab to item 1 of billingTabs
    set editingPage to do JavaScript EDIT_SCRIPT in billingTab
    if editingPage then return "busy"
    set previousLoad to do JavaScript "String(performance.timeOrigin)" in billingTab
    do JavaScript "location.reload(); 'reloading'" in billingTab
    repeat 30 times
        delay 0.5
        try
            set currentLoad to do JavaScript "String(performance.timeOrigin)" in billingTab
            if currentLoad is not previousLoad then
                set resultJSON to do JavaScript READ_SCRIPT in billingTab
                if resultJSON is not "" then return resultJSON
            end if
        end try
    end repeat
    return "unreadable"
end tell
""".replace("BILLING_URL", BILLING_URL)
    .replace("READ_SCRIPT", script_literal(READ_BALANCE_JS))
    .replace("EDIT_SCRIPT", script_literal(EDITING_JS))
)


def parse_balance(payload, organization, now, source="safari_billing"):
    try:
        value = json.loads(payload)
        url = urlsplit(value["url"])
        if (
            url.scheme != "https"
            or url.netloc != "platform.openai.com"
            or url.path.rstrip("/") != "/settings/organization/billing/overview"
        ):
            raise ValueError
        if value["organization"] != organization:
            raise CollectorError(
                "The connected browser is showing a different OpenAI organization. "
                "Select the organization configured for automatic credit checks."
            )
        amount = value["amount"].replace("−", "-")
        if (
            not re.fullmatch(
                r"-?\s*(?:US\$|USD|\$)\s*-?\s*(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}", amount
            )
            or amount.count("-") > 1
        ):
            raise ValueError
        number = re.sub(r"US\$|USD|\$|,|\s", "", amount)
        return APICreditBalance(balance=Decimal(number), observed_at=now, source=source)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise CollectorError(
            "The OpenAI billing page did not contain a verified API credit balance. "
            "Keep its billing overview signed in and try again."
        ) from None


async def collect_credit(organization: str, now: datetime):
    if sys.platform != "darwin":
        raise CollectorError("Automatic API credit checks require Safari on this Mac.")
    if not organization.strip():
        raise CollectorError("Enter the OpenAI organization for automatic credit checks.")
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
            "Safari did not respond. Check for a macOS Automation permission prompt "
            "or an open Safari dialog, then try Check now."
        ) from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        error = stderr.decode(errors="replace")
        if "-1743" in error:
            raise CollectorError(
                "Allow the monitor to control Safari in macOS System Settings > "
                "Privacy & Security > Automation, then retry."
            )
        if "JavaScript" in error:
            raise CollectorError(
                "Safari blocks page reading. Automatic checks require Safari's "
                "Develop > Allow JavaScript from Apple Events setting."
            )
        raise CollectorError("Safari could not read the OpenAI billing tab. Try again.")
    payload = stdout.decode(errors="replace").strip()
    if payload in ("closed", "missing"):
        raise CollectorError("Keep one signed-in OpenAI billing overview tab open in Safari.")
    if payload == "ambiguous":
        raise CollectorError("Keep only one OpenAI billing overview tab open in Safari.")
    if payload == "busy":
        raise CollectorError("The billing page is being edited. Credit checks will retry later.")
    return parse_balance(payload, organization, now)
