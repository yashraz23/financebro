"""The Screenshot Reader (SPEC §3 Lane 2, §7.1 step 2): image in, JSON out, no tools.

`OpenRouterReader` calls the `reader` role from config/models.yaml. `FakeReader` stands in on a
local stack without an OpenRouter key (development and e2e tests): it knows the readings of the
evaluation screenshots by their pixel size and returns one clearly labelled sample otherwise. It
can never run in production (`get_reader`).

Nothing here logs the image, the prompt or the reply. A reply that doesn't match the schema
becomes the fixed error code `unreadable_reply`; pydantic's error text (which quotes the input)
is dropped on purpose.
"""

import base64
import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Protocol

from pydantic import ValidationError

from core.config import REPO_ROOT, Settings, get_settings
from core.llm import ErrorCode, OpenRouter, Usage, role_config
from core.prompts import load_prompt
from pipelines.inbox.schema import RESPONSE_SCHEMA, ScreenshotResult

READINGS_FILE = REPO_ROOT / "evals" / "screenshots" / "readings.json"
FAKE_MODEL = "fake/reader"


@dataclass(frozen=True)
class ReadOutcome:
    result: ScreenshotResult | None
    usage: Usage | None
    error: ErrorCode | None
    model: str


class Reader(Protocol):
    @property
    def model(self) -> str: ...

    def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome: ...


def user_message(jpeg: bytes, today: date) -> list[dict[str, object]]:
    """Text first, then the image (OpenRouter's guidance). The date is data for filling in a
    missing year, nothing more."""
    image = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    return [
        {
            "type": "text",
            "text": f"The user's date today is {today.isoformat()}. Read this screenshot.",
        },
        {"type": "image_url", "image_url": {"url": image}},
    ]


def parse_reply(content: str) -> ScreenshotResult | None:
    try:
        return ScreenshotResult.model_validate(json.loads(content))
    except (ValueError, ValidationError):  # JSONDecodeError is a ValueError
        return None


class OpenRouterReader:
    def __init__(self, client: OpenRouter, model: str | None = None) -> None:
        self._client = client
        self._override = model
        self.model = model or role_config("reader").model or ""

    def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome:
        reply = self._client.chat(
            "reader",
            [
                {"role": "system", "content": load_prompt("reader")},
                {"role": "user", "content": user_message(jpeg, today)},
            ],
            schema=RESPONSE_SCHEMA,
            model=self._override,
        )
        model = reply.usage.model if reply.usage else self.model
        if reply.error is not None or reply.content is None:
            return ReadOutcome(None, reply.usage, reply.error or "reader_failed", model)
        result = parse_reply(reply.content)
        if result is None:
            return ReadOutcome(None, reply.usage, "unreadable_reply", model)
        return ReadOutcome(result, reply.usage, None, model)


SAMPLE = ScreenshotResult.model_validate(
    {
        "is_financial": True,
        "transactions": [
            {
                "kind": "purchase",
                "amount_text": "$12.34",
                "currency": "USD",
                "merchant": "Sample Shop (test reader)",
                "occurred_at": None,
                "suggested_category": "other",
                "unsure_about": ["occurred_at"],
            }
        ],
    }
)


class FakeReader:
    """Local stand-in: the evaluation screenshots' true readings, keyed by pixel size (which
    survives the browser's re-encoding), and a labelled sample for anything else."""

    model = FAKE_MODEL

    def __init__(self, readings: dict[tuple[int, int], ScreenshotResult]) -> None:
        self._readings = readings

    def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome:
        result = self._readings.get((width, height), SAMPLE)
        return ReadOutcome(result, Usage(FAKE_MODEL, "fake", 0, 0, 0), None, FAKE_MODEL)


def load_readings() -> dict[tuple[int, int], ScreenshotResult]:
    if not READINGS_FILE.exists():
        return {}
    cases = json.loads(READINGS_FILE.read_text(encoding="utf-8"))
    return {(c["width"], c["height"]): ScreenshotResult.model_validate(c["reading"]) for c in cases}


def reader_for(s: Settings) -> Reader | None:
    """The reader for these settings, or None when screenshot reading isn't available.

    The fake runs only when the environment is local or test AND the database is on this
    machine, so a production deploy that lost its ENV setting still can't use it."""
    local = s.env in ("local", "test") and s.database_is_local
    if s.reader_mode == "off":
        return None
    if s.reader_mode == "fake" or (s.reader_mode == "auto" and not s.openrouter_api_key):
        return FakeReader(load_readings()) if local else None
    return OpenRouterReader(OpenRouter(s.openrouter_api_key))


@lru_cache
def get_reader() -> Reader | None:
    return reader_for(get_settings())
