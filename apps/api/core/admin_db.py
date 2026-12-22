"""Connection that BYPASSES row-level security.

Only demo seeding (demo/) and scheduled jobs (pipelines/, from M5) may import this. Code that
serves user requests (routes/) must use core.db.user_session; tests/test_boundaries.py fails if
routes/ imports this module or the secret key.
"""

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from core.config import get_settings


@lru_cache
def get_admin_engine() -> Engine:
    return create_engine(
        get_settings().admin_database_url, pool_pre_ping=True, echo=False, hide_parameters=True
    )
