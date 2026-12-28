"""Creates the demo people and the two test users in the LOCAL database.

    uv run python -m demo.seed             # create whoever is missing
    uv run python -m demo.seed --if-empty  # what `pnpm dev` runs: nothing to do if Maya exists
    uv run python -m demo.seed --reset     # delete them and recreate with 90 fresh days

Logins (local only): maya|devon|rosa|walt@demo.test and test-a|test-b@example.test, all with
the password in DEMO_PASSWORD. Refuses to run unless ENV is local/test and Supabase is localhost.
"""

import argparse
import json
import os
import sys
import uuid
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import Connection, text

from core.admin_db import get_admin_engine
from core.config import get_settings
from demo.generate import (
    PERSONAS,
    DemoData,
    Row,
    generate,
    generate_test_pair,
    local_today,
)

# Fixed, public, local-only passwords (the guard below refuses anything but the local stack).
DEMO_PASSWORD = "demo-pass-1"  # noqa: S105  (documented in README.md)
API_USER_LOCAL_PASSWORD = "api_user_local_only"  # noqa: S105  (matches supabase/seed.sql)
JSONB_COLUMNS = {"repeat_rule", "payload"}
PROFILE_COLUMNS = {
    "country", "home_currency", "time_zone", "income_pattern", "help_first", "buffer_minor"
}  # fmt: skip
PERSONA_EMAILS = {p: f"{p}@demo.test" for p in PERSONAS}
TEST_EMAILS = ("test-a@example.test", "test-b@example.test")


def _guard() -> None:
    """Local stack by default. A hosted project only when DEMO_SEED_REMOTE_HOST names its exact
    host (docs/DEPLOY.md), so demo users can't be written to the wrong database by accident."""
    s = get_settings()
    host = urlparse(s.supabase_url).hostname
    local = s.env in ("local", "test") and host in ("127.0.0.1", "localhost")
    allowed_remote = os.environ.get("DEMO_SEED_REMOTE_HOST")
    if not local and (not allowed_remote or allowed_remote != host):
        sys.exit(
            "demo.seed only runs against the local stack. To seed a hosted project on purpose, set "
            f"DEMO_SEED_REMOTE_HOST={host} (see docs/DEPLOY.md)."
        )
    if not s.supabase_secret_key:
        sys.exit("SUPABASE_SECRET_KEY is missing: run `node scripts/env.mjs` at the repo root")


def _admin_headers() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _find_user(conn: Connection, email: str) -> str | None:
    found = conn.execute(text("select id from auth.users where email = :e"), {"e": email})
    value = found.scalar_one_or_none()
    return str(value) if value else None


def _create_user(email: str) -> uuid.UUID:
    r = httpx.post(
        f"{get_settings().supabase_url}/auth/v1/admin/users",
        headers=_admin_headers(),
        json={"email": email, "password": DEMO_PASSWORD, "email_confirm": True},
        timeout=15,
    )
    r.raise_for_status()
    return uuid.UUID(r.json()["id"])


def _delete_user(user_id: str) -> None:
    httpx.delete(
        f"{get_settings().supabase_url}/auth/v1/admin/users/{user_id}",
        headers=_admin_headers(),
        timeout=15,
    ).raise_for_status()


def _insert(conn: Connection, table: str, rows: list[Row]) -> None:
    if not rows:
        return
    columns = sorted(set().union(*rows))
    placeholders = ", ".join(
        f"cast(:{c} as jsonb)" if c in JSONB_COLUMNS else f":{c}" for c in columns
    )
    # Table and column names come from demo/generate.py, never from input.
    stmt = text(f"insert into public.{table} ({', '.join(columns)}) values ({placeholders})")  # noqa: S608
    params: list[dict[str, Any]] = []
    for row in rows:
        values = {c: row.get(c) for c in columns}
        for c in JSONB_COLUMNS & set(columns):
            if values[c] is not None:
                values[c] = json.dumps(values[c])
        params.append(values)
    conn.execute(stmt, params)


def _write(conn: Connection, user_id: uuid.UUID, data: DemoData) -> None:
    profile = {k: v for k, v in data.profile.items() if k in PROFILE_COLUMNS}
    if profile:
        sets = ", ".join(f"{k} = :{k}" for k in profile)
        conn.execute(
            text(
                f"update public.profiles set {sets}, age_confirmed_at = :now, is_demo = true"  # noqa: S608
                " where user_id = :u"
            ),
            {**profile, "now": datetime.now(UTC), "u": str(user_id)},
        )
    for table, rows in data.tables():
        _insert(conn, table, rows)


def _ensure_local_api_user_password(conn: Connection) -> None:
    # `pnpm dev` applies migrations without running supabase/seed.sql, so set it here too.
    conn.execute(text(f"alter role api_user with password '{API_USER_LOCAL_PASSWORD}'"))


def seed(*, if_empty: bool = False, reset: bool = False, anchor: date | None = None) -> None:
    _guard()
    # Each persona's "today" is their own local date, so no demo transaction lands in their future.
    now = datetime.now(UTC)
    engine = get_admin_engine()
    all_emails = [*PERSONA_EMAILS.values(), *TEST_EMAILS]

    with engine.begin() as conn:
        if urlparse(get_settings().supabase_url).hostname in ("127.0.0.1", "localhost"):
            _ensure_local_api_user_password(conn)  # never touch a hosted api_user password
        existing = {email: _find_user(conn, email) for email in all_emails}

    if if_empty and existing[PERSONA_EMAILS["maya"]]:
        print("demo data already present (use --reset for 90 fresh days)")
        return
    if reset:
        for old_id in filter(None, existing.values()):
            _delete_user(old_id)
        existing = dict.fromkeys(all_emails)

    created = []
    for persona, email in PERSONA_EMAILS.items():
        if existing[email]:
            continue
        new_id = _create_user(email)
        with engine.begin() as conn:
            persona_anchor = anchor or local_today(persona, now)
            _write(conn, new_id, generate(persona, new_id, persona_anchor))
        created.append(email)

    if not any(existing[e] for e in TEST_EMAILS):
        a_id, b_id = _create_user(TEST_EMAILS[0]), _create_user(TEST_EMAILS[1])
        a_data, b_data = generate_test_pair(a_id, b_id, anchor or now.date())  # test pair is UTC
        with engine.begin() as conn:
            _write(conn, a_id, a_data)
            _write(conn, b_id, b_data)
        created.extend(TEST_EMAILS)

    if created:
        print(f"created {', '.join(created)} (password: {DEMO_PASSWORD})")
    else:
        print("all demo and test users already exist")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--if-empty", action="store_true", help="do nothing if Maya exists")
    parser.add_argument("--reset", action="store_true", help="delete and recreate demo users")
    args = parser.parse_args()
    seed(if_empty=args.if_empty, reset=args.reset)


if __name__ == "__main__":
    main()
