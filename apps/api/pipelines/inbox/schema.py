"""What the Screenshot Reader returns (SPEC §7.1 step 2), and the JSON schema sent to the model.

The reader copies what it sees; it never does arithmetic and never decides what gets saved. Code
parses `amount_text` (money.parse) and the user confirms every proposal (SPEC §2 rules 1 and 3).
"""

from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

ReadKind = Literal[
    "purchase", "refund", "transfer_in", "transfer_out", "payment_request", "declined",
    "pending_hold",
]  # fmt: skip

MAX_TRANSACTIONS = 25  # per image; more is almost certainly a misread list, and is reported


class ReadTransaction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: ReadKind
    amount_text: str | None = Field(default=None, max_length=64)  # exactly as shown
    currency: str | None = Field(default=None, max_length=8)  # ISO code, null if unclear
    merchant: str | None = Field(default=None, max_length=200)
    occurred_at: datetime | None = None  # null if not shown
    suggested_category: str = Field(default="other", max_length=60)
    unsure_about: list[str] = Field(default_factory=list, max_length=10)


class ScreenshotResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    is_financial: bool
    transactions: list[ReadTransaction] = Field(default_factory=list, max_length=200)


_NULLABLE_STRING = {"type": ["string", "null"]}
_FIELDS = list(ReadTransaction.model_fields)  # strict mode: every field is required (or null)

# Hand-written rather than generated, so it stays inside the subset every structured-output
# provider accepts (no "format", no "$ref"); pydantic validates the reply afterwards.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["is_financial", "transactions"],
    "properties": {
        "is_financial": {"type": "boolean"},
        "transactions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": _FIELDS,
                "properties": {
                    "kind": {"type": "string", "enum": list(get_args(ReadKind))},
                    "amount_text": {
                        **_NULLABLE_STRING,
                        "description": "The amount exactly as shown, with its symbol and sign.",
                    },
                    "currency": {
                        **_NULLABLE_STRING,
                        "description": "ISO 4217 code if the screen makes it clear, else null.",
                    },
                    "merchant": _NULLABLE_STRING,
                    "occurred_at": {
                        **_NULLABLE_STRING,
                        "description": "ISO 8601 date or date-time if shown, else null.",
                    },
                    "suggested_category": {"type": "string"},
                    "unsure_about": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}
