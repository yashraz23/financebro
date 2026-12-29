"""Code that serves user requests can never reach the connection that bypasses RLS (SPEC §6)."""

import ast
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
ADMIN_ALLOWED = {"demo", "tests"}  # seeding and test fixtures
# The Night Watch job runs each user as that user (D-020): only its local command-line runner
# (refused outside local and test) may look a user up through the admin connection.
ADMIN_ALLOWED_FILES = {
    ("pipelines", "night_watch", "__main__.py"),
    ("pipelines", "coach", "eval.py"),  # local-only harness: makes throwaway people
}


def _py_files() -> list[Path]:
    return [p for p in API_DIR.rglob("*.py") if ".venv" not in p.parts]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


def test_only_jobs_and_seeding_import_the_admin_connection() -> None:
    offenders = []
    for path in _py_files():
        parts = path.relative_to(API_DIR).parts
        if parts[0] in ADMIN_ALLOWED or parts in ADMIN_ALLOWED_FILES or path.name == "admin_db.py":
            continue
        if any(name.startswith("core.admin_db") for name in _imports(path)):
            offenders.append(str(path.relative_to(API_DIR)))
    assert not offenders, f"only {sorted(ADMIN_ALLOWED)} may import core.admin_db: {offenders}"


def test_routes_never_touch_the_secret_key_or_open_connections() -> None:
    offenders = []
    for path in (API_DIR / "routes").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if (
            "supabase_secret_key" in source
            or "create_engine" in source
            or "admin_database_url" in source
        ):
            offenders.append(path.name)
    assert not offenders, f"routes must use core.db.get_user_db only: {offenders}"


def test_database_errors_never_carry_user_values() -> None:
    from core.admin_db import get_admin_engine
    from core.db import get_engine

    # SQLAlchemy puts bound parameters (amounts, merchants) in error text unless told not to.
    assert get_engine().hide_parameters is True
    assert get_admin_engine().hide_parameters is True


def test_only_the_night_watch_job_switches_to_its_role() -> None:
    """`set local role night_watch` gives the job's writes (notices, delivery claims). Only the
    job's own code may do it, never a route or service directly."""
    allowed = {("pipelines", "night_watch", "job.py"), ("pipelines", "night_watch", "notices.py")}
    offenders = [
        str(path.relative_to(API_DIR))
        for path in _py_files()
        if "set local role night_watch" in path.read_text(encoding="utf-8")
        and path.relative_to(API_DIR).parts not in allowed
        and path.relative_to(API_DIR).parts[0] != "tests"
    ]
    assert not offenders, offenders


def test_no_policy_reads_more_of_the_login_than_its_user_id() -> None:
    """The job acts as a user with claims holding only `sub` and `role` (D-020). A policy reading
    email or other claims would behave differently for it, so none may."""
    migrations = API_DIR.parent.parent / "supabase" / "migrations"
    for sql in migrations.glob("*.sql"):
        body = sql.read_text(encoding="utf-8")
        assert "auth.jwt()" not in body and "auth.email()" not in body, sql.name
