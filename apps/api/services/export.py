"""Everything the app holds about one person, for "Export my data" (SPEC §9; DECISIONS D-025).

Read in the person's own session, so row-level security decides what is theirs: their own rows,
and for shared groups what a member can already see. `EXPORTED` and `LEFT_OUT` together name every
public table (tested against the database), so a new table can't be forgotten silently.
"""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

EXPORTED: dict[str, str] = {
    "profiles": "*",
    "accounts": "*",
    "balance_snapshots": "*",
    "transactions": "*",
    "bills": "*",
    "bill_occurrences": "*",
    "incomes": "*",
    "groups": "*",
    "group_members": "*",
    "expenses": "*",
    "expense_shares": "*",
    "recurring_expenses": "*",
    "recurring_expense_shares": "*",
    "settlements": "*",
    "group_activity": "*",
    "proposals": "*",
    "uploads": "*",
    "alerts": "*",
    "memories": "*",
    "chat_messages": "*",
    "coach_usage": "*",
    "llm_usage": "*",
    # Only what the person can be shown: never the encrypted address or keys.
    "push_subscriptions": "id, created_at, device_label, last_ok_at",
    "calendar_sources": "id, created_at, kind, label, last_attempt_on, last_fetched_at,"
    " last_error_code",
}
LEFT_OUT: dict[str, str] = {
    "upload_images": "the screenshots themselves: deleted within a day, visible in the Inbox",
    "group_invites": "holds only one-way hashes of invite links",
    "calendar_seen": "one-way hashes of calendar events already looked at",
    "alert_state": "the reminder job's bookkeeping",
    "night_watch_runs": "the reminder job's bookkeeping",
    "push_days": "the reminder job's bookkeeping",
    "app_settings": "about the app, not a person",
    "waitlist": "only for people without an account: signing up removes the row",
}


# Logins behind shared rows (the person's own, or another member's) mean nothing outside the app.
_HIDDEN = {"user_id", "created_by", "used_by"}


def _plain(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return None  # hashes: nothing a person can read
    return (
        value if isinstance(value, (str, int, float, bool, list, dict, type(None))) else str(value)
    )


def export(db: Session, email: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "exported_at": datetime.now(UTC).isoformat(),
        "email": email,
        "about": "Amounts are whole numbers in the currency's smallest unit (1234 USD = $12.34).",
    }
    for table, columns in EXPORTED.items():
        rows = db.execute(text(f"select {columns} from public.{table}")).mappings()  # noqa: S608
        out[table] = [{k: _plain(v) for k, v in r.items() if k not in _HIDDEN} for r in rows]
    return out
