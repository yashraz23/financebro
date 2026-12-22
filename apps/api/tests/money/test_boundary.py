"""SPEC §5: money/ can't import from agents/, pipelines/ or routes/, and can't make network calls.

Every import in money/ must be the money package itself or a pure standard-library module.
"""

import ast
import sys
from pathlib import Path

import pytest

MONEY_DIR = Path(__file__).resolve().parents[2] / "money"

# Standard-library modules that reach the network, other processes or the outside world.
BANNED_STDLIB = {
    "socket",
    "ssl",
    "http",
    "urllib",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
    "telnetlib",
    "xmlrpc",
    "asyncio",
    "selectors",
    "subprocess",
    "multiprocessing",
    "webbrowser",
    "email",
}


def _imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import stays inside money/
                continue
            found.append((node.lineno, node.module or ""))
    return found


def _money_files() -> list[Path]:
    return sorted(MONEY_DIR.rglob("*.py"))


def test_money_package_exists() -> None:
    assert _money_files(), "apps/api/money has no Python files"


@pytest.mark.parametrize("path", _money_files(), ids=lambda p: p.name)
def test_money_imports_only_pure_stdlib_and_itself(path: Path) -> None:
    bad = []
    for lineno, module in _imports(path):
        top = module.split(".")[0]
        if top == "money":
            continue
        if top in BANNED_STDLIB or top not in sys.stdlib_module_names:
            bad.append(f"{path.name}:{lineno} imports {module}")
    assert not bad, "money/ must stay pure (SPEC §5): " + "; ".join(bad)


def test_boundary_check_catches_a_bad_import(tmp_path: Path) -> None:
    sample = tmp_path / "bad.py"
    sample.write_text("import httpx\nfrom routes import health\nimport socket\n", encoding="utf-8")
    modules = [m.split(".")[0] for _, m in _imports(sample)]
    flagged = [m for m in modules if m in BANNED_STDLIB or m not in sys.stdlib_module_names]
    assert flagged == ["httpx", "routes", "socket"]
