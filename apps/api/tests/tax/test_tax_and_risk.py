"""The Tax Guide's library and page, and the scam check (SPEC §7.6, §7.7, §12 M7; D-024)."""

import re

import pytest

from pipelines.tax.facts import NOTE, TAX_PAGE, all_links
from pipelines.tax.library import search
from services.risk import config, scam_check


@pytest.mark.parametrize(
    ("question", "must_find"),
    [
        ("self-employed net earnings $400 file return", "$400 or more"),
        ("estimated tax payment due January 15, 2027", "January 15, 2027"),
        ("enhanced deduction seniors age 65 $6,000", "6,000"),
        ("nonresident alien standard deduction students India", "India"),
        ("2026 standard deduction single", "16,100"),
    ],
)
def test_the_library_finds_the_source_for_each_fact(question: str, must_find: str) -> None:
    found = search(question, k=5)
    assert any(must_find in c.text for c in found), [c.title for c in found]
    assert all(c.url.startswith("https://www.irs.gov/") for c in found)


def test_each_section_knows_its_tax_year() -> None:
    pub519 = [c for c in search("nonresident alien", k=10) if "Publication 519" in c.title]
    assert pub519 and all(c.tax_year == 2025 for c in pub519)  # the 2025 edition, said as such


def test_every_claim_on_the_taxes_page_has_an_irs_link() -> None:
    for section in TAX_PAGE["sections"]:
        for item in section["items"]:
            assert item["url"].startswith("https://www.irs.gov/"), item
            assert item["source"]
    assert TAX_PAGE["note"] == NOTE
    text = " ".join(i["text"] for s in TAX_PAGE["sections"] for i in s["items"])
    facts = ("April 15, 2027", "January 15, 2027", "$16,100", "$400", "$6,000", "$75,000", "India")
    for fact in facts:
        assert fact in text, fact
    assert len(set(all_links())) >= 10


@pytest.mark.parametrize(
    "message",
    [
        "URGENT: your account is suspended. Verify within 24 hours at http://bank-secure.example",
        "This is the IRS. Pay the penalty with gift cards today or a warrant will be issued.",
        "Hi, it's your bank's fraud department. Read me the verification code we just sent.",
        "E-ZPass: unpaid toll of $4.15. Pay now at ezpass-tolls.top to avoid late fees.",
        "Chase alert: unusual sign-in. Reply YES if this was you or visit chase-secure.xyz",
        "Hi mom, this is my new number. Can you send $300 through Zelle today?",
    ],
)
def test_a_scam_message_gets_its_warning_signs(message: str) -> None:
    result = scam_check(message)
    assert len(result["warning_signs"]) >= 2
    assert "safe" not in result["summary"].lower() or "doesn't mean it's safe" in result["summary"]


def test_a_plain_message_is_never_called_safe() -> None:
    result = scam_check("See you at lunch tomorrow?")
    assert result["warning_signs"] == []
    assert result["summary"] == (
        "No signs from my list, but scams change all the time: that doesn't make it safe."
    )


def test_cutoffs_live_in_one_config_file() -> None:
    cfg = config()
    assert cfg["housing_share"] == 0.40 and cfg["emergency_cushion_months"] == 1
    assert re.fullmatch(r"\d+", str(cfg["double_charge_hours"]))
