"""Private request/response bridge to the resident native WebKit browser owner."""

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field

from ..models import Model
from .openai_costs import CollectorError


class BrowserOpen(Model):
    provider: Literal["claude", "openai"]


class BrowserReply(Model):
    id: str
    provider: Literal["claude", "openai"]
    payload: str | None = Field(default=None, max_length=1_048_576)
    error: str | None = Field(default=None, max_length=500)


async def browser_request(
    directory: Path | None, provider: str, action: str = "read", timeout: float = 45
) -> str:
    if directory is None:
        raise CollectorError("The in-app browser requires the installed Mac background helper.")
    if provider not in ("claude", "openai") or action not in ("read", "open"):
        raise CollectorError("Unsupported in-app browser request.")
    identity = uuid4().hex
    requests, responses = directory / "requests", directory / "responses"
    for folder in (directory, requests, responses):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)
    request = requests / f"{identity}.json"
    response = responses / f"{identity}.json"
    temporary = requests / f".{identity}.tmp"
    try:
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(
                {
                    "id": identity,
                    "provider": provider,
                    "action": action,
                    "created_at": datetime.now(UTC).isoformat(),
                },
                stream,
            )
        temporary.replace(request)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if response.is_file():
                with response.open("rb") as stream:
                    raw = stream.read(1_048_577)
                if len(raw) > 1_048_576:
                    raise ValueError("Oversized browser response")
                reply = BrowserReply.model_validate_json(raw)
                if reply.id != identity or reply.provider != provider:
                    raise ValueError("Mismatched browser response")
                if reply.error:
                    raise CollectorError(reply.error)
                if action == "open":
                    return "opened"
                if not reply.payload:
                    raise ValueError("Empty browser response")
                return reply.payload
            await asyncio.sleep(0.1)
        raise CollectorError(
            "The in-app browser did not respond. Open Account browsers in the monitor "
            "and check its sign-in, then retry."
        )
    except (OSError, ValueError):
        raise CollectorError(
            "The in-app browser response could not be verified. Try again."
        ) from None
    finally:
        for path in (request, response, temporary):
            path.unlink(missing_ok=True)
