"""The Coach's checks without a database or model (SPEC §3, §7.5; §2 rule 1; DECISIONS D-023)."""

import pytest

from pipelines.coach import memory
from pipelines.coach.skeptic import Grounding, amounts_in, split_sentences


def test_amounts_are_read_with_their_currency() -> None:
    assert amounts_in("You'd be down to $1,140.00, then €12 and 300 rupees.", "USD") == [
        (114000, "USD"),
        (1200, "EUR"),
        (30000, "INR"),
    ]
    assert amounts_in("Spend 3 days, then 12 more.", "USD") == []  # no sign: not money


def test_only_numbers_the_coach_was_given_pass() -> None:
    g = Grounding("USD")
    g.add_result({"currency": "USD", "low": {"amount_minor": 2050}, "balance_minor": 114000})
    g.add_text(["Can I afford a $400 flight?"])
    assert g.ungrounded("You'd be down to about $20 on Jan 7.") == []  # rounded to a whole unit
    assert g.ungrounded("Your balance is $1,140.00 and the flight is $400.") == []
    assert g.ungrounded("That leaves $740.") == [(74000, "USD")]  # worked out: refused
    assert g.ungrounded("About €20 in euros.") == [(2000, "EUR")]  # wrong currency


def test_sentences_are_split_as_they_complete() -> None:
    done, rest = split_sentences("You're Tight. The low is $20 on Thu")
    assert done == ["You're Tight. "] and rest == "The low is $20 on Thu"


@pytest.mark.parametrize(
    ("value", "said"),
    [
        ("Has a work visa until May", ""),
        ("Takes medication for anxiety", ""),
        ("Card number 4111 1111 1111 1111", ""),
        ("Savings goal is $2,000", "I want to save $1,500"),  # an amount they didn't say
    ],
)
def test_memory_never_keeps_sensitive_details_or_made_up_amounts(value: str, said: str) -> None:
    with pytest.raises(memory.MemoryRefused):
        memory.check("note", value, said, "USD")


def test_memory_keeps_goals_and_style() -> None:
    assert memory.check("savings_goal", "Save $2,000 by June", "save $2,000 by June", "USD") == (
        "savings_goal",
        "Save $2,000 by June",
    )
    assert memory.check("coaching_style", "Short and blunt", "", "USD")[1] == "Short and blunt"
    with pytest.raises(memory.MemoryRefused):
        memory.check("Not A Key!", "x", "", "USD")
