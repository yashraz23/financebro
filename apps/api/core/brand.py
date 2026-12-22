"""The app name and tagline come only from the repo-root brand.json (SPEC §5).

Never type the name in apps/: scripts/check-brand.mjs fails the build if you do. Prompts use the
`{app_name}` placeholder and are filled by core/prompts.py.
"""

import json
from dataclasses import dataclass

from core.config import REPO_ROOT


@dataclass(frozen=True)
class Brand:
    name: str
    short_name: str
    tagline: str
    support_email: str


def load_brand() -> Brand:
    raw = json.loads((REPO_ROOT / "brand.json").read_text(encoding="utf-8"))
    return Brand(
        name=raw["name"],
        short_name=raw["short_name"],
        tagline=raw["tagline"],
        support_email=raw.get("support_email", ""),
    )


brand = load_brand()
