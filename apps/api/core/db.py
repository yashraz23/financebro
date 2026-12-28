"""The only way a user request reaches the database (SPEC §6 Access; docs/DECISIONS.md D-005).

`user_session` opens one transaction, hands the caller's verified claims to Postgres with
`set_config(..., true)` and switches to the `authenticated` role with `set local role`. Both
settings end with the transaction, so nothing leaks onto the pooled connection, and row-level
security decides every row the request can see or change.

The engine logs in as `api_user`, which owns no tables and is NOINHERIT: without the role switch
every query fails with a permission error instead of reading other users' data.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from core.auth import Claims, current_user
from core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # echo stays off: SQL logs would contain amounts and merchants (SPEC §9).
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        echo=False,
        hide_parameters=True,
    )


@contextmanager
def user_session(claims: Claims, engine: Engine | None = None) -> Iterator[Session]:
    """A session whose every query runs as the signed-in user, inside one transaction."""
    with Session(engine or get_engine()) as session, session.begin():
        session.execute(
            text("select set_config('request.jwt.claims', :claims, true)"),
            {"claims": json.dumps(claims.raw)},
        )
        session.execute(text("set local role authenticated"))
        yield session


def get_user_db(claims: Annotated[Claims, Depends(current_user)]) -> Iterator[Session]:
    """FastAPI dependency: a per-request session scoped to the caller."""
    with user_session(claims) as session:
        yield session


# Routes take `db: UserDb`. scope="function" commits before the response is sent, so a client
# that refreshes right after a 200 always sees the change, and a failed commit is a 500, never a
# 200 for something that didn't happen.
UserDb = Annotated[Session, Depends(get_user_db, scope="function")]


def affected(result: object) -> int:
    """Rows an INSERT/UPDATE/DELETE touched (the typed Result doesn't expose rowcount)."""
    return int(getattr(result, "rowcount", 0) or 0)
