"""Typing things in: onboarding, transactions, bills and balance corrections (SPEC §7.0, §7.3, §6).

Every write runs as the user (RLS) and every amount is integer minor units in a known currency.
"""

import json
from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.db import get_user_db
from money.currency import UnknownCurrencyError, minor_unit_exponent
from money.schedule import ScheduleError, parse_rule

router = APIRouter(tags=["entries"])
MAX_MINOR = 10**13

Repeat = Literal["once", "weekly", "biweekly", "monthly", "yearly"]
BillType = Literal[
    "housing", "utilities", "insurance", "card_payment", "loan", "childcare",
    "medical", "education", "subscription", "tax", "other",
]  # fmt: skip


def _currency(code: str | None) -> str | None:
    if code is None:
        return None
    upper = code.upper()
    try:
        minor_unit_exponent(upper)
    except UnknownCurrencyError:
        raise ValueError(f"unknown currency {code!r}") from None
    return upper


def _repeat_rule(repeat: Repeat, anchor: date) -> dict[str, Any] | None:
    if repeat == "once":
        return None
    if repeat == "yearly":
        rule: dict[str, Any] = {"freq": "yearly", "dates": [anchor.strftime("%m-%d")]}
    else:
        rule = {"freq": repeat, "interval": 1, "anchor_date": anchor.isoformat()}
    parse_rule(rule)  # the money core must be able to read whatever we store
    return rule


def _json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value)


# ---- Onboarding (SPEC §7.0: every question can be skipped) -----------------------------------


class NextIncome(BaseModel):
    name: str = Field(default="Income", min_length=1, max_length=80)
    amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    date: date
    repeat: Repeat = "once"


class BiggestBill(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    due_on: date
    repeat: Repeat = "monthly"
    type: BillType = "other"


class Onboarding(BaseModel):
    age_confirmed: Literal[True]  # the one required answer (SPEC §1: 18 or older)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    home_currency: str | None = None
    time_zone: str | None = Field(default=None, max_length=64)
    income_pattern: Literal["regular", "varies", "fixed", "none"] | None = None
    help_first: Literal["spending", "bills", "splits", "taxes"] | None = None
    balance_minor: int | None = Field(default=None, ge=-MAX_MINOR, le=MAX_MINOR)
    daily_spend_estimate_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    next_income: NextIncome | None = None
    biggest_bill: BiggestBill | None = None

    @field_validator("home_currency")
    @classmethod
    def _known_currency(cls, value: str | None) -> str | None:
        return _currency(value)


INCOME_PATTERN = {"regular": "regular", "fixed": "fixed", "varies": "irregular", "none": "one_time"}


@router.post("/onboarding")
def onboard(body: Onboarding, db: Annotated[Session, Depends(get_user_db)]) -> dict[str, Any]:
    """Save the first-two-minutes answers and set up what the Runway needs, in one transaction."""
    db.execute(
        text(
            "update public.profiles set country = coalesce(:country, country),"
            " home_currency = coalesce(:cur, home_currency), time_zone = coalesce(:tz, time_zone),"
            " income_pattern = coalesce(:pattern, income_pattern),"
            " help_first = coalesce(:help, help_first),"
            " daily_spend_estimate_minor = coalesce(:estimate, daily_spend_estimate_minor),"
            " age_confirmed_at = coalesce(age_confirmed_at, now())"
        ),
        {
            "country": body.country,
            "cur": body.home_currency,
            "tz": body.time_zone,
            "pattern": body.income_pattern,
            "help": body.help_first,
            "estimate": body.daily_spend_estimate_minor,
        },
    )
    currency = (
        body.home_currency
        or db.execute(text("select home_currency from public.profiles")).scalar_one_or_none()
    )
    created: dict[str, Any] = {"account_id": None, "income_id": None, "bill_id": None}
    if currency is None:
        return created  # no currency yet: nothing with money in it can be created

    if body.balance_minor is not None:
        account_id = db.execute(
            text(
                "select id from public.accounts where type = 'checking' and currency = :cur"
                " and archived_at is null order by created_at limit 1"
            ),
            {"cur": currency},
        ).scalar_one_or_none()
        if account_id is None:
            account_id = db.execute(
                text(
                    "insert into public.accounts (name, type, currency)"
                    " values ('Main account', 'checking', :cur) returning id"
                ),
                {"cur": currency},
            ).scalar_one()
        db.execute(
            text(
                "insert into public.balance_snapshots"
                " (account_id, amount_minor, currency, as_of, source)"
                " values (:a, :amt, :cur, now(), 'onboarding')"
            ),
            {"a": account_id, "amt": body.balance_minor, "cur": currency},
        )
        created["account_id"] = str(account_id)

    if body.next_income is not None:
        pattern = INCOME_PATTERN.get(body.income_pattern or "", "one_time")
        if body.next_income.repeat != "once" and pattern == "one_time":
            pattern = "regular"
        created["income_id"] = str(
            db.execute(
                text(
                    "insert into public.incomes (name, amount_minor, currency, pattern,"
                    " repeat_rule, next_on, confirmed, account_id)"
                    " values (:n, :amt, :cur, :p, cast(:rule as jsonb),"
                    " :next, :confirmed, :acct) returning id"
                ),
                {
                    "n": body.next_income.name,
                    "amt": body.next_income.amount_minor,
                    "cur": currency,
                    "p": pattern,
                    "rule": _json(_repeat_rule(body.next_income.repeat, body.next_income.date)),
                    "next": body.next_income.date,
                    "confirmed": pattern in ("regular", "fixed"),
                    "acct": created["account_id"],
                },
            ).scalar_one()
        )

    if body.biggest_bill is not None:
        created["bill_id"] = str(
            _insert_bill(db, currency, body.biggest_bill.model_dump(), created["account_id"])
        )
    return created


def _insert_bill(db: Session, currency: str, bill: dict[str, Any], account_id: str | None) -> UUID:
    rule = _repeat_rule(bill["repeat"], bill["due_on"])
    bill_id: UUID = db.execute(
        text(
            "insert into public.bills (name, amount_minor, currency, type, repeat_rule,"
            " next_due_on, account_id)"
            " values (:n, :amt, :cur, :type, cast(:rule as jsonb), :due, :acct) returning id"
        ),
        {
            "n": bill["name"],
            "amt": bill["amount_minor"],
            "cur": currency,
            "type": bill["type"],
            "rule": _json(rule),
            "due": bill["due_on"],
            "acct": account_id,
        },
    ).scalar_one()
    db.execute(
        text(
            "insert into public.bill_occurrences (bill_id, due_on, amount_minor, currency, status)"
            " values (:b, :due, :amt, :cur, 'due')"
        ),
        {"b": bill_id, "due": bill["due_on"], "amt": bill["amount_minor"], "cur": currency},
    )
    return bill_id


# ---- Transactions (manual entry) --------------------------------------------------------------


class NewTransaction(BaseModel):
    account_id: UUID
    kind: Literal["purchase", "refund", "income"]
    amount_minor: int = Field(gt=0, le=MAX_MINOR, description="always positive; kind sets the sign")
    merchant: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=60)
    occurred_on: date | None = None


@router.post("/transactions", status_code=status.HTTP_201_CREATED)
def add_transaction(
    body: NewTransaction, db: Annotated[Session, Depends(get_user_db)]
) -> dict[str, Any]:
    account = (
        db.execute(
            text("select id, currency from public.accounts where id = :id and archived_at is null"),
            {"id": body.account_id},
        )
        .mappings()
        .one_or_none()
    )
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    signed = -body.amount_minor if body.kind == "purchase" else body.amount_minor
    # "Now" and "today" use the database clock (the same clock as balance snapshots), so an entry
    # always lands after a same-day balance correction. A past day is stamped at noon UTC.
    occurred_at = (
        datetime.combine(body.occurred_on, time(12, 0), UTC)
        if body.occurred_on is not None and body.occurred_on < datetime.now(UTC).date()
        else None
    )
    row = (
        db.execute(
            text(
                "insert into public.transactions (account_id, amount_minor, currency, kind,"
                " merchant, category, occurred_at, source)"
                " values (:a, :amt, :cur, :kind, :m, :c, coalesce(:at, now()), 'manual')"
                " returning id, amount_minor, currency, kind, merchant, category, occurred_at"
            ),
            {
                "a": body.account_id,
                "amt": signed,
                "cur": account["currency"],
                "kind": body.kind,
                "m": body.merchant,
                "c": body.category,
                "at": occurred_at,
            },
        )
        .mappings()
        .one()
    )
    return {**row, "id": str(row["id"])}


@router.get("/transactions")
def list_transactions(
    db: Annotated[Session, Depends(get_user_db)], limit: int = 50
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "select t.id, t.account_id, a.name as account_name, t.amount_minor, t.currency, t.kind,"
            " t.merchant, t.category, t.occurred_at, t.status from public.transactions t"
            " join public.accounts a on a.id = t.account_id"
            " order by t.occurred_at desc limit :limit"
        ),
        {"limit": max(1, min(limit, 200))},
    ).mappings()
    return [{**r, "id": str(r["id"]), "account_id": str(r["account_id"])} for r in rows]


# ---- Bills ------------------------------------------------------------------------------------


class NewBill(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    due_on: date
    repeat: Repeat = "monthly"
    type: BillType = "other"
    account_id: UUID | None = None


@router.get("/bills")
def list_bills(db: Annotated[Session, Depends(get_user_db)]) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "select id, name, type, amount_minor, amount_is_estimate, currency, next_due_on,"
            " repeat_rule, autopay, account_id from public.bills where archived_at is null"
            " order by next_due_on, name"
        )
    ).mappings()
    return [
        {**r, "id": str(r["id"]), "account_id": str(r["account_id"]) if r["account_id"] else None}
        for r in rows
    ]


@router.post("/bills", status_code=status.HTTP_201_CREATED)
def add_bill(body: NewBill, db: Annotated[Session, Depends(get_user_db)]) -> dict[str, str]:
    currency = db.execute(text("select home_currency from public.profiles")).scalar_one_or_none()
    if body.account_id is not None:
        currency = db.execute(
            text("select currency from public.accounts where id = :id"), {"id": body.account_id}
        ).scalar_one_or_none()
        if currency is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    if currency is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Choose your currency first.")
    try:
        bill_id = _insert_bill(
            db, currency, body.model_dump(), str(body.account_id) if body.account_id else None
        )
    except ScheduleError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "That repeat can't be used."
        ) from exc
    return {"id": str(bill_id)}


class MarkPaid(BaseModel):
    due_on: date


@router.post("/bills/{bill_id}/paid")
def mark_bill_paid(
    bill_id: UUID, body: MarkPaid, db: Annotated[Session, Depends(get_user_db)]
) -> dict[str, str]:
    bill = (
        db.execute(
            text("select amount_minor, currency from public.bills where id = :id"), {"id": bill_id}
        )
        .mappings()
        .one_or_none()
    )
    if bill is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bill not found.")
    db.execute(
        text(
            "insert into public.bill_occurrences (bill_id, due_on, amount_minor, currency, status)"
            " values (:b, :due, :amt, :cur, 'paid')"
            " on conflict (bill_id, due_on) do update set status = 'paid'"
        ),
        {"b": bill_id, "due": body.due_on, "amt": bill["amount_minor"], "cur": bill["currency"]},
    )
    return {"status": "paid"}


@router.delete("/bills/{bill_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_bill(bill_id: UUID, db: Annotated[Session, Depends(get_user_db)]) -> None:
    """Archive (not delete), so past payments keep their history."""
    archived = db.execute(
        text(
            "update public.bills set archived_at = now()"
            " where id = :id and archived_at is null returning id"
        ),
        {"id": bill_id},
    ).scalar_one_or_none()
    if archived is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bill not found.")


# ---- Balance correction (SPEC §6: "one-tap way to correct it") -------------------------------


class Correction(BaseModel):
    amount_minor: int = Field(ge=-MAX_MINOR, le=MAX_MINOR)


@router.post("/accounts/{account_id}/balance", status_code=status.HTTP_201_CREATED)
def correct_balance(
    account_id: UUID, body: Correction, db: Annotated[Session, Depends(get_user_db)]
) -> dict[str, Any]:
    currency = db.execute(
        text("select currency from public.accounts where id = :id and archived_at is null"),
        {"id": account_id},
    ).scalar_one_or_none()
    if currency is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    db.execute(
        text(
            "insert into public.balance_snapshots"
            " (account_id, amount_minor, currency, as_of, source)"
            " values (:a, :amt, :cur, now(), 'manual')"
        ),
        {"a": account_id, "amt": body.amount_minor, "cur": currency},
    )
    return {"account_id": str(account_id), "amount_minor": body.amount_minor, "currency": currency}
