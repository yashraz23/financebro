"""SPEC §5: money/ can't import from agents/, pipelines/ or routes/, and can't make network calls.

Allowlist, not denylist: every import in money/ must be money itself or one of the pure
standard-library modules below. Anything else (database drivers, the clock, randomness, dynamic
imports, networking, logging handlers) fails until someone deliberately adds it here. Money code
also never reads the clock: `today` is always passed in.
"""

import ast
from pathlib import Path

import pytest

MONEY_DIR = Path(__file__).resolve().parents[2] / "money"

ALLOWED = {
    "__future__", "typing", "dataclasses", "enum", "decimal", "fractions", "datetime",
    "calendar", "collections", "itertools", "functools", "operator", "math", "bisect", "heapq",
    "re", "abc", "types",
    "unicodedata",  # money.parse normalises full-width digits and no-break spaces (pure lookup)
}  # fmt: skip
CLOCK_CALLS = {"today", "now", "utcnow", "time", "monotonic", "perf_counter"}


def _imports(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import stays inside money/
                continue
            found.append((node.lineno, node.module or ""))
    return found


def _bad_imports(tree: ast.AST) -> list[str]:
    return [
        f"{lineno}: {module}"
        for lineno, module in _imports(tree)
        if module.split(".")[0] not in ALLOWED | {"money"}
    ]


def _clock_reads(tree: ast.AST) -> list[str]:
    return [
        f"{node.lineno}: .{node.func.attr}()"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in CLOCK_CALLS
    ]


def _money_files() -> list[Path]:
    return sorted(MONEY_DIR.rglob("*.py"))


def _parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_money_package_exists() -> None:
    assert _money_files(), "apps/api/money has no Python files"


@pytest.mark.parametrize("path", _money_files(), ids=lambda p: p.name)
def test_money_imports_only_allowed_modules(path: Path) -> None:
    bad = _bad_imports(_parse(path))
    assert not bad, f"{path.name} imports outside the money allowlist (SPEC §5): {bad}"


@pytest.mark.parametrize("path", _money_files(), ids=lambda p: p.name)
def test_money_never_reads_the_clock(path: Path) -> None:
    reads = _clock_reads(_parse(path))
    assert not reads, f"{path.name} reads the clock; pass `today` in instead: {reads}"


def test_the_checks_catch_bad_code() -> None:
    sample = ast.parse(
        "import httpx\nfrom routes import health\nimport socket\nimport sqlite3\n"
        "import socketserver\nimport time\nimport random\nfrom decimal import Decimal\n"
        "from money.currency import minor_unit_exponent\n"
        "from datetime import date\nx = date.today()\n"
    )
    flagged = [entry.split(": ")[1] for entry in _bad_imports(sample)]
    assert flagged == ["httpx", "routes", "socket", "sqlite3", "socketserver", "time", "random"]
    assert _clock_reads(sample) == ["11: .today()"]
