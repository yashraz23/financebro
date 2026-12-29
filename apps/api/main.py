"""FastAPI entry point. Run `pnpm dev` at the repo root, or `uv run uvicorn main:app`."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from core.brand import brand
from core.config import get_settings
from routes import (
    accounts,
    calendar,
    coach,
    entries,
    health,
    inbox,
    jobs,
    launch,
    me,
    notifications,
    runway,
    splits,
    taxes,
)


async def validation_error(_: Request, exc: Exception) -> JSONResponse:
    """422 without echoing what was sent: inputs can contain amounts and merchants (SPEC §9)."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    safe = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in errors]
    return JSONResponse(status_code=422, content={"detail": safe})


def create_app() -> FastAPI:
    settings = get_settings()
    # These libraries log request URLs (a Google calendar's secret address, a push endpoint).
    for name in ("httpx", "httpcore", "urllib3", "requests", "pywebpush"):
        logging.getLogger(name).setLevel(logging.WARNING)
    app = FastAPI(title=f"{brand.name} API", description=brand.tagline)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_exception_handler(RequestValidationError, validation_error)
    app.include_router(health.router)
    app.include_router(me.router)
    app.include_router(accounts.router)
    app.include_router(runway.router)
    app.include_router(entries.router)
    app.include_router(inbox.router)
    app.include_router(splits.router)
    app.include_router(notifications.router)
    app.include_router(jobs.router)
    app.include_router(calendar.router)
    app.include_router(coach.router)
    app.include_router(taxes.router)
    app.include_router(launch.router)
    return app


app = create_app()
