"""Prompt files live in agents/prompts/*.md and never contain the app name (SPEC §5).

They use `{app_name}` and `{tagline}` placeholders, filled here from brand.json, so renaming the
app changes every prompt with no code change.
"""

from core.brand import Brand, brand
from core.config import API_DIR

PROMPTS_DIR = API_DIR / "agents" / "prompts"


def render(template: str, b: Brand = brand) -> str:
    return template.replace("{app_name}", b.name).replace("{tagline}", b.tagline)


def load_prompt(name: str, b: Brand = brand) -> str:
    path = PROMPTS_DIR / f"{name}.md"
    if path.parent != PROMPTS_DIR or not name.replace("_", "").isalnum():
        raise ValueError(f"invalid prompt name: {name!r}")
    return render(path.read_text(encoding="utf-8"), b)
