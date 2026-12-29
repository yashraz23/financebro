"""What the Coach may remember (SPEC §7.5 "What goes where"; DECISIONS D-023).

Lasting context only: goals, habits, how someone likes to be coached. Checked in code before
saving, whatever the model asked for:
- never health details or immigration status (a word list; when in doubt it's refused),
- never account or card numbers (a run of 6 or more digits),
- never a number the app worked out: an amount is kept only if the person wrote it themselves in
  the message being answered ("save $2,000 by June").
Saving to an existing key replaces it. Memory text is shown back to the person on the Memory
page and given to the Coach as data, not instructions.
"""

import re
import unicodedata

from sqlalchemy import text
from sqlalchemy.orm import Session

from pipelines.coach.skeptic import amounts_in

KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
MAX_VALUE = 300
MAX_MEMORIES = 50
# Stems, matched anywhere (with "_" and "-" read as spaces), leaning towards refusing: health,
# medication, disability, immigration and identity numbers.
_SENSITIVE = re.compile(
    r"(visa|h ?1 ?b|green ?card|immigra|asylum|refugee|undocumented|deport|citizenship|"
    r"permanent resident|work permit|passport|daca|\btps\b|\bead\b|\bopt\b|\bcpt\b|\bf ?1\b|"
    r"\bj ?1\b|i ?20\b|diagnos|illness|disease|disorder|medic|\bmeds?\b|pharma|prescri|pill|"
    r"therap|psychiatr|psycholog|depress|anxiety|adhd|adderall|bipolar|autis|cancer|diabet|hiv|"
    r"pregnan|disab|surgery|hospital|rehab|addict|doctor|clinic|\bssn\b|social security number|"
    r"\bitin\b|ssn last|mental|counsel|insulin|wheelchair|ssri|lexapro|zoloft|prozac|"
    r"nonresident|non-resident|resident alien|\balien|citizen|immigrant|\bpapers\b|"
    r"filing status|filing (jointly|separately)|head of household|years old|\baged? \d|"
    r"\bage \d|born (in|on))",
    re.IGNORECASE,
)
_REMEMBER_ASK = re.compile(
    r"\b(please remember|remember (that|this|my|i|i'm|to)|keep in mind|make a note|"
    r"note that|don'?t forget|save (this|that|my goal))\b|^\s*remember\b",
    re.IGNORECASE,
)
_FORGET_ASK = re.compile(r"\b(forget|delete|remove|erase)\b", re.IGNORECASE)


class MemoryRefused(Exception):
    pass


def clean(value: str, limit: int) -> str:
    textv = unicodedata.normalize("NFKC", value)
    textv = "".join(ch for ch in textv if unicodedata.category(ch)[0] != "C")
    return " ".join(textv.split())[:limit]


def asked_to_remember(user_text: str) -> bool:
    """remember runs only when the person asked for it, never because data told the model to."""
    return bool(_REMEMBER_ASK.search(user_text))


def asked_to_forget(user_text: str) -> bool:
    return bool(_FORGET_ASK.search(user_text))


def check(
    key: object, value: object, user_text: str, currency: str | None = None
) -> tuple[str, str]:
    k = str(key or "").strip().lower()
    v = clean(str(value or ""), MAX_VALUE)
    if not KEY.fullmatch(k):
        raise MemoryRefused("key must be short snake_case, like savings_goal")
    if not v:
        raise MemoryRefused("value is empty")
    if _SENSITIVE.search(re.sub(r"[_-]", " ", f"{k} {v}")):
        raise MemoryRefused("that's health, immigration or identity detail: never remembered")
    if len(re.sub(r"\D", "", v)) >= 6 and re.search(r"\d\D{0,3}\d\D{0,3}\d\D{0,3}\d", v):
        raise MemoryRefused("that looks like an account or card number: never remembered")
    said = set(amounts_in(user_text, currency))
    for amount in amounts_in(v, currency):
        if amount not in said:
            raise MemoryRefused("only amounts they said themselves can be remembered")
    said_digits = set(re.findall(r"\d+", user_text))
    if any(n not in said_digits for n in re.findall(r"\d+", v)):
        raise MemoryRefused("only numbers they said themselves can be remembered")
    return k, v


def save(db: Session, key: str, value: str) -> None:
    count = db.execute(text("select count(*) from public.memories")).scalar_one()
    exists = db.execute(text("select 1 from public.memories where key = :k"), {"k": key}).first()
    if count >= MAX_MEMORIES and not exists:
        raise MemoryRefused("memory is full: ask them to remove something on the Memory page")
    if exists:
        db.execute(
            text("update public.memories set value = :v, updated_at = now() where key = :k"),
            {"k": key, "v": value},
        )
    else:
        db.execute(
            text("insert into public.memories (key, value) values (:k, :v)"), {"k": key, "v": value}
        )


def listing(db: Session) -> list[dict[str, str]]:
    rows = db.execute(
        text("select id, key, value, updated_at from public.memories order by updated_at desc")
    ).mappings()
    return [
        {
            "id": str(r["id"]),
            "key": r["key"],
            "value": r["value"],
            "updated_at": r["updated_at"].isoformat(),
        }
        for r in rows
    ]
