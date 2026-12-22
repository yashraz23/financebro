from fastapi.testclient import TestClient

from core.brand import Brand, brand
from core.prompts import load_prompt, render
from main import app


def test_openapi_title_comes_from_brand_json() -> None:
    with TestClient(app) as client:
        assert client.get("/openapi.json").json()["info"]["title"] == f"{brand.name} API"


def test_prompts_fill_the_app_name_from_brand_json() -> None:
    coach = load_prompt("coach")
    assert brand.name in coach
    assert "{app_name}" not in coach


def test_renaming_changes_every_prompt() -> None:
    other = Brand(
        name="Pocket Pilot", short_name="Pilot", tagline="Fly your money.", support_email=""
    )
    rendered = render("Hi from {app_name}. {tagline}", other)
    assert rendered == "Hi from Pocket Pilot. Fly your money."
