"""Run Night Watch by hand (local and test only):

    uv run python -m pipelines.night_watch [--user EMAIL] [--now 2026-12-28T08:05:00+00:00]

--user limits the run to one person (looked up through the admin connection, so this runner refuses
any environment but local and test); --now pretends it's another moment. Pushes and emails go out
only if configured (VAPID keys, EMAIL_TRANSPORT=smtp for the local Mailpit at :54324).
"""

import argparse
import sys
from datetime import datetime
from uuid import UUID

from sqlalchemy import text

from core.config import get_settings
from pipelines.night_watch import job


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Night Watch once.")
    parser.add_argument("--user", help="only this person's email")
    parser.add_argument("--now", help="ISO time with offset, e.g. 2026-12-28T08:05:00-06:00")
    args = parser.parse_args(argv)
    if get_settings().env not in ("local", "test"):
        print("This runner is for local and test only; the hosted job runs from Supabase Cron.")
        return 2
    now = datetime.fromisoformat(args.now) if args.now else None
    if now is not None and now.tzinfo is None:
        print("--now needs a time-zone offset.")
        return 2
    only = None
    if args.user:
        from core.admin_db import get_admin_engine  # local-only lookup, imported only here

        with get_admin_engine().connect() as conn:
            found = conn.execute(
                text("select id from auth.users where email = :e"), {"e": args.user}
            ).scalar_one_or_none()
        if found is None:
            print("No such user.")
            return 1
        target = UUID(str(found))
        only = target.__eq__
    report = job.run(job.default_deps(), now, only=only)
    print(
        f"users looked at {report.users_seen}, run {report.users_run}, notices"
        f" {report.alerts_created}, pushes {report.pushes_sent}, emails {report.emails_sent},"
        f" errors {report.errors or 0}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
