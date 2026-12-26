"""Manually recorded Claude subscription allowance, separate from API billing."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from .models import Model


class ClaudeWindow(Model):
    label: Literal["Current session", "Weekly · all models", "Weekly · Sonnet"]
    used_percent: float = Field(ge=0, le=100)
    resets_at: AwareDatetime


class ClaudeAccount(Model):
    account: str = Field(min_length=1, max_length=120)
    plan: Literal["Not specified", "Pro", "Max 5x", "Max 20x", "Team", "Enterprise"] = (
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
        if any(window.resets_at <= self.observed_at for window in self.windows):
            raise ValueError("Reset times must be after the observation time.")
        return self


def claude_card(account: ClaudeAccount | None, now: datetime) -> dict:
    card = {
        "id": "claude",
        "title": "Claude · subscription allowance",
        "source": "manual",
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
            "Manual observation from Claude Settings → Usage. Check now does not update it.",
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
        expired = any(window.resets_at <= now for window in account.windows)
        card.update(
            data_status="reset_due"
            if expired
            else "stale"
            if now - account.observed_at > timedelta(hours=48)
            else "current",
            reset_at=min(window.resets_at for window in account.windows).isoformat(),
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
        if expired:
            card["details"].append(
                "A recorded window has reset. Record usage again to confirm capacity."
            )
    return card
