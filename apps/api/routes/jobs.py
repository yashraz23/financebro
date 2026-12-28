"""The hourly trigger for Night Watch (SPEC §7.3, §11; DECISIONS D-020).

Supabase Cron POSTs here with the shared token (pg_net waits at most a few seconds), so the route
answers 202 at once and the job runs in a background thread, one at a time per process. The job
is safe to run twice, and a per-user lease stops two processes working on the same user. The route
takes no body and no parameters: nothing a caller sends can change what the job does.
"""

import hashlib
import hmac
import logging
import threading
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, status

from core.config import get_settings
from pipelines.night_watch import job

router = APIRouter(tags=["jobs"])
log = logging.getLogger("night_watch")
_running = threading.Lock()
MIN_TOKEN = 32


def _token_ok(given: str | None) -> bool:
    expected = get_settings().job_token
    if not given or not expected:
        return False
    # Compare digests: compare_digest on str refuses non-ASCII (a crafted header would be a 500).
    return hmac.compare_digest(
        hashlib.sha256(given.encode("latin-1", "replace")).digest(),
        hashlib.sha256(expected.encode()).digest(),
    )


def _work() -> None:
    try:
        report = job.run(job.default_deps())
        log.info(
            "night watch: %d users run, %d notices, %d pushes, %d emails, %d errors",
            report.users_run,
            report.alerts_created,
            report.pushes_sent,
            report.emails_sent,
            sum(report.errors.values()),
        )
    except Exception as exc:
        log.warning("night watch failed: %s", type(exc).__name__)
    finally:
        _running.release()


@router.post("/jobs/night-watch", status_code=status.HTTP_202_ACCEPTED)
def night_watch(x_job_token: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    if not _token_ok(x_job_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not allowed.")
    if len(get_settings().job_token) < MIN_TOKEN:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The job isn't set up.")
    if not _running.acquire(blocking=False):
        return {"status": "already_running"}
    threading.Thread(target=_work, name="night-watch", daemon=True).start()
    return {"status": "started"}
