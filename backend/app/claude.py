"""Claude subscription allowance from Safari or a saved manual fallback."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from .models import Model


class ClaudeWindow(Model):
    label: Literal["Current session", "Weekly · all models", "Weekly · Sonnet"]
    used_percent: float = Field(ge=0, le=100)
    resets_at: AwareDatetime | None = None
    not_started: bool = False

    @model_validator(mode="after")
    def validate_reset(self):
        if self.not_started:
            if (
                self.label != "Current session"
                or self.used_percent != 0
                or self.resets_at is not None
            ):
                raise ValueError("An unstarted session must report zero usage and no reset time.")
        elif self.resets_at is None:
            raise ValueError("A started allowance window needs a reset time.")
        return self


class ClaudeAccount(Model):
    account: str = Field(min_length=1, max_length=120)
    plan: Literal["Not specified", "Pro", "Max", "Max 5x", "Max 20x", "Team", "Enterprise"] = (
        "Not specified"
    )
    observed_at: AwareDatetime
    windows: list[ClaudeWindow] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_windows(self):
        self.account = self.account.strip()
        if not self.account:
            raise ValueError("Enter an account name or email.")
        if len({window.label for window in self.windows}) != len(self.windows):
            raise ValueError("Record each allowance window once.")
        if any(
            window.resets_at and window.resets_at <= self.observed_at for window in self.windows
        ):
            raise ValueError("Reset times must be after the observation time.")
        return self


class ClaudeSyncSettings(Model):
    enabled: bool = False
    account: str = Field(default="", max_length=120)
    browser: Literal["safari", "in_app"] = "safari"

    @property
    def observation_scope(self):
        return self.account if self.browser == "safari" else "in_app:" + self.account

    @model_validator(mode="after")
    def normalize(self):
        self.account = self.account.strip()
        if self.enabled and not self.account:
            raise ValueError("Enter the Claude account name shown in its account menu.")
        return self


def claude_card(
    account: ClaudeAccount | None,
    now: datetime,
    automatic: bool = False,
    browser: str = "safari",
) -> dict:
    card = {
        "id": "claude",
        "title": "Claude · subscription allowance",
        "source": "live" if automatic else "manual",
        "usage_source": ("in_app_browser" if browser == "in_app" else "safari_usage")
        if automatic
        else "manual",
        "data_status": "not_configured",
        "remaining": "Unknown",
        "remaining_value": None,
        "unit": "allowance",
        "used_percent": None,
        "reset_at": None,
        "last_updated": account.observed_at.isoformat() if account else None,
        "account": account.model_dump(mode="json") if account else None,
        "details": [
            "Claude subscription / Claude Code allowance; separate from Anthropic API credits.",
            "The connected browser reads the Usage page every five minutes and with Check now."
            if automatic
            else "Manual observation from Claude Settings → Usage.",
            "Record every window shown for your models; an omitted limit may restrict access.",
            "Extra usage is not included in this allowance and can incur separate charges.",
        ],
        "windows": [],
        "error": None,
    }
    if account is None:
        return card
    card["details"].insert(0, f"Account: {account.account} · Plan: {account.plan}.")
    card["data_status"] = "unavailable"
    if account.observed_at > now:
        card["data_status"] = "future_observation"
    elif account.windows:
        limiting = max(account.windows, key=lambda window: window.used_percent)
        resets = [window.resets_at for window in account.windows if window.resets_at is not None]
        expired = any(reset <= now for reset in resets)
        card.update(
            data_status="reset_due"
            if expired
            else "stale"
            if now - account.observed_at
            > (timedelta(minutes=10) if automatic else timedelta(hours=48))
            else "current",
            reset_at=min(resets).isoformat() if resets else None,
            windows=[window.model_dump(mode="json") for window in account.windows],
        )
        if not expired:
            card.update(
                remaining=f"{100 - limiting.used_percent:g}%",
                remaining_value=str(100 - limiting.used_percent),
                used_percent=limiting.used_percent,
            )
        for window in account.windows:
            card["details"].append(f"{window.label}: {window.used_percent:g}% used.")
            if window.not_started:
                card["details"].append(
                    "Current session starts with your first message; no reset time yet."
                )
        if expired:
            card["details"].append(
                "A recorded window has reset. Record usage again to confirm capacity."
            )
    return card
