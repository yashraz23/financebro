"""Risk checks (SPEC §7.7; DECISIONS D-024). Separate checks, each with its reason. No score.

All code, in the person's own session. Every number comes from their ledger, bills and Runway;
the cutoffs live in config/risk.yaml and are called the app's rule of thumb, never a standard.
A check without enough data says so ("unknown") instead of guessing (rule 8).
"""

import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

import yaml
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.brand import brand
from core.config import API_DIR
from pipelines.inbox.dedupe import normalize_merchant
from pipelines.night_watch.text import money
from services.runway import build_runway, load_inputs

Status = Literal["ok", "flag", "unknown"]
MONTHLY = {"weekly": 52 / 12, "biweekly": 26 / 12, "monthly": 1, "yearly": 1 / 12}


@lru_cache
def config() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load((API_DIR / "config" / "risk.yaml").read_text("utf-8"))
    return loaded


@dataclass(frozen=True)
class Check:
    id: str
    name: str
    status: Status
    reason: str
    rule: str


def _rule(text_: str) -> str:
    return f"{brand.name}'s rule of thumb: {text_}"


def _monthly_bill(amount: int | None, rule: Any) -> float:
    freq = (rule or {}).get("freq") if isinstance(rule, dict) else None
    return (amount or 0) * MONTHLY.get(freq or "", 0)


def run_checks(db: Session, now: datetime | None = None) -> list[Check]:
    now = now or datetime.now(UTC)
    cfg = config()
    runway = build_runway(load_inputs(db, now))
    cur = runway["currency"]
    out: list[Check] = []

    # 1. Overdraft
    st = runway["status"]
    if not runway.get("balance_updated_at") or not cur:
        out.append(
            Check(
                "overdraft",
                "Overdraft",
                "unknown",
                "Add a balance so the Runway can look ahead.",
                _rule("your Runway shows Tight or Trouble."),
            )
        )
    else:
        low = runway["low"]
        reason = (
            f"Your Runway is {st.title()}: lowest about {money(low['amount_minor'], cur, 'down')} on {low['date']}."
            if st != "clear"
            else "Your Runway is Clear for the next 35 days."
        )
        out.append(
            Check(
                "overdraft",
                "Overdraft",
                "flag" if st != "clear" else "ok",
                reason,
                _rule("your Runway shows Tight or Trouble."),
            )
        )

    lookback = cfg["lookback_days"]
    since = now - timedelta(days=lookback)
    months = lookback / 30

    def total(sql: str) -> int:
        return int(db.execute(text(sql), {"s": since, "c": cur}).scalar_one() or 0)

    spent = total(
        "select coalesce(sum(-amount_minor), 0) from public.transactions where currency = :c"
        " and kind = 'purchase' and status = 'posted' and amount_minor < 0 and occurred_at >= :s"
    )
    income = total(
        "select coalesce(sum(amount_minor), 0) from public.transactions where currency = :c"
        " and kind = 'income' and status = 'posted' and occurred_at >= :s"
    )
    bills = (
        db.execute(
            text(
                "select name, type, amount_minor, currency, repeat_rule from public.bills where archived_at is null"
            )
        )
        .mappings()
        .all()
    )
    monthly_bills = sum(
        _monthly_bill(b["amount_minor"], b["repeat_rule"]) for b in bills if b["currency"] == cur
    )

    # 2. Emergency cushion
    savings = int(
        db.execute(
            text(
                "select coalesce(sum(s.amount_minor), 0) from public.accounts a join lateral ("
                " select amount_minor from public.balance_snapshots b where b.account_id = a.id"
                " order by as_of desc limit 1) s on true"
                " where a.type = 'savings' and a.currency = :c and a.archived_at is null"
            ),
            {"c": cur},
        ).scalar_one()
        or 0
    )
    essentials = spent / months + monthly_bills
    need = cfg["emergency_cushion_months"]
    if not cur or essentials <= 0:
        out.append(
            Check(
                "cushion",
                "Emergency cushion",
                "unknown",
                "Not enough spending history yet.",
                _rule(f"savings cover at least {need} month of spending and bills."),
            )
        )
    else:
        cover = savings / essentials
        out.append(
            Check(
                "cushion",
                "Emergency cushion",
                "flag" if cover < need else "ok",
                f"Savings of {money(savings, cur)} cover about {cover:.1f} months of your usual spending and bills.",
                _rule(f"savings cover at least {need} month of spending and bills."),
            )
        )

    # 3. Housing load
    housing = sum(
        _monthly_bill(b["amount_minor"], b["repeat_rule"])
        for b in bills
        if b["type"] == "housing" and b["currency"] == cur
    )
    share = cfg["housing_share"]
    if housing <= 0:
        out.append(
            Check(
                "housing",
                "Housing cost",
                "unknown",
                "No rent or mortgage bill added.",
                _rule(f"rent or mortgage stays under {share:.0%} of income."),
            )
        )
    elif income <= 0:
        out.append(
            Check(
                "housing",
                "Housing cost",
                "unknown",
                "No income recorded in the last 3 months.",
                _rule(f"rent or mortgage stays under {share:.0%} of income."),
            )
        )
    else:
        ratio = housing / (income / months)
        out.append(
            Check(
                "housing",
                "Housing cost",
                "flag" if ratio > share else "ok",
                f"Housing is about {ratio:.0%} of your average monthly income.",
                _rule(f"rent or mortgage stays under {share:.0%} of income."),
            )
        )

    # 4. Card debt growing: more charged than paid, month after month
    n = cfg["card_growth_months"]
    rows = db.execute(
        text(
            "select a.name, date_trunc('month', t.occurred_at) as m, sum(-t.amount_minor) as net"
            " from public.transactions t join public.accounts a on a.id = t.account_id"
            " where a.type = 'credit_card' and t.status = 'posted'"
            " and t.occurred_at >= date_trunc('month', now()) - make_interval(months => :n)"
            " and t.occurred_at < date_trunc('month', now()) group by 1, 2 order by 1, 2"
        ),
        {"n": n},
    ).all()
    by_card: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        by_card[r.name].append(int(r.net))
    growing = [
        name for name, nets in by_card.items() if len(nets) >= n and all(v > 0 for v in nets[-n:])
    ]
    if not by_card:
        out.append(
            Check(
                "cards",
                "Card balances",
                "unknown" if not rows else "ok",
                "No card activity in the last few months.",
                _rule(f"no card balance grows {n} months in a row."),
            )
        )
    else:
        out.append(
            Check(
                "cards",
                "Card balances",
                "flag" if growing else "ok",
                (
                    f"{', '.join(growing)}: more charged than paid for {n} months in a row."
                    if growing
                    else "No card balance has grown month after month."
                ),
                _rule(f"no card balance grows {n} months in a row."),
            )
        )

    # 5. Tax set-aside
    pattern = db.execute(text("select income_pattern from public.profiles")).scalar_one_or_none()
    tax_bill = any(b["type"] == "tax" for b in bills)
    if pattern != "varies":
        out.append(
            Check(
                "tax",
                "Tax set-aside",
                "ok",
                "Your income isn't marked as self-employed or varying.",
                _rule("self-employed income has a tax payment planned."),
            )
        )
    else:
        out.append(
            Check(
                "tax",
                "Tax set-aside",
                "ok" if tax_bill else "flag",
                "A tax payment is planned."
                if tax_bill
                else "Your income varies, and no tax payment is planned. Self-employed people usually pay estimated tax.",
                _rule("self-employed income has a tax payment planned."),
            )
        )

    charges = db.execute(
        text(
            "select merchant, -amount_minor as paid, currency, occurred_at from public.transactions"
            " where kind = 'purchase' and status = 'posted' and amount_minor < 0 and merchant is not null"
            " and occurred_at >= now() - interval '120 days' order by occurred_at"
        )
    ).all()

    # 6. Price creep: the same merchant, monthly, charging more than last time
    series: dict[str, list[Any]] = defaultdict(list)
    for c in charges:
        series[normalize_merchant(c.merchant)].append(c)
    creep = []
    for key, items in series.items():
        if key and len(items) >= 2:
            a, b = items[-2], items[-1]
            if (
                25 <= (b.occurred_at - a.occurred_at).days <= 35
                and b.paid > a.paid
                and a.currency == b.currency
            ):
                creep.append(
                    f"{b.merchant} went from {money(a.paid, a.currency)} to {money(b.paid, b.currency)}"
                )
    out.append(
        Check(
            "price_creep",
            "Price creep",
            "flag" if creep else "ok",
            "; ".join(creep[:3]) + "." if creep else "No repeat charge went up since last time.",
            _rule("a repeat charge doesn't go up."),
        )
    )

    # 7. Double charge
    hours = cfg["double_charge_hours"]
    doubles = []
    recent = [c for c in charges if c.occurred_at >= now - timedelta(days=30)]
    for i, a in enumerate(recent):
        for b in recent[i + 1 :]:
            if (b.occurred_at - a.occurred_at) > timedelta(hours=hours):
                break
            if (
                normalize_merchant(a.merchant) == normalize_merchant(b.merchant)
                and a.paid == b.paid
                and a.currency == b.currency
            ):
                doubles.append(
                    f"{a.merchant} {money(a.paid, a.currency)} twice on {a.occurred_at.date()}"
                )
    out.append(
        Check(
            "double_charge",
            "Double charge",
            "flag" if doubles else "ok",
            "; ".join(dict.fromkeys(doubles)) + ". Check it isn't a mistake."
            if doubles
            else "No matching charges within a day of each other.",
            _rule(f"the same merchant and amount twice within {hours} hours is worth a look."),
        )
    )

    # 8. Unusual spend
    ratio = cfg["unusual_spend_ratio"]
    floor = cfg["unusual_spend_min_minor"]
    cats = db.execute(
        text(
            "select coalesce(category, 'other') as cat,"
            " sum(-amount_minor) filter (where occurred_at >= now() - interval '7 days') as week,"
            " sum(-amount_minor) filter (where occurred_at < now() - interval '7 days') / 8.0 as avg"
            " from public.transactions where currency = :c and kind = 'purchase' and status = 'posted'"
            " and amount_minor < 0 and occurred_at >= now() - interval '63 days' group by 1"
        ),
        {"c": cur},
    ).all()
    unusual = [
        f"{r.cat}: {money(int(r.week), cur)} this week vs about {money(int(r.avg), cur)} usually"
        for r in cats
        if cur
        and r.week
        and r.avg
        and r.week > ratio * float(r.avg)
        and r.week - float(r.avg) >= floor
    ]
    out.append(
        Check(
            "unusual_spend",
            "Unusual spending",
            "flag" if unusual else ("ok" if cats else "unknown"),
            "; ".join(unusual[:3]) + "."
            if unusual
            else (
                "Spending looks like your usual weeks."
                if cats
                else "Not enough spending history yet."
            ),
            _rule(
                f"a category over {ratio:g}x its usual week, and {money(floor, cur or 'USD')} more, is worth a look."
            ),
        )
    )
    return out


def as_dicts(checks: list[Check]) -> list[dict[str, str]]:
    return [asdict(c) for c in checks]


# ---- Scam check: warning signs only, never "safe" ------------------------------------------------

SIGNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "It rushes you (act now, within 24 hours, final notice).",
        re.compile(
            r"\b(urgent|immediately|act now|within \d+ ?(hours?|minutes?)|final (notice|warning)|right away|expires? today|suspended)\b",
            re.I,
        ),
    ),
    (
        "It asks for gift cards, crypto, a wire transfer or a payment app.",
        re.compile(
            r"\b(gift ?cards?|itunes|google play card|bitcoin|crypto|usdt|wire (transfer|money)|western union|moneygram|zelle|venmo|cash ?app)\b",
            re.I,
        ),
    ),
    (
        "It asks for a code, password, PIN or your full card or account number.",
        re.compile(
            r"\b(verification code|one[- ]time (code|password)|otp|password|pin\b|security code|cvv|full (card|account) number|social security number|ssn)\b",
            re.I,
        ),
    ),
    (
        "It claims to be a bank, the IRS, police or a delivery company.",
        re.compile(
            r"\b(irs|internal revenue|your bank|fraud department|police|sheriff|usps|ups|fedex|dhl|amazon support|apple support|microsoft support)\b",
            re.I,
        ),
    ),
    (
        "It threatens arrest, fines or a closed account.",
        re.compile(
            r"\b(arrest|warrant|lawsuit|legal action|penalt(y|ies)|account (will be )?(closed|locked|frozen))\b",
            re.I,
        ),
    ),
    (
        "It promises a prize, refund or easy money.",
        re.compile(
            r"\b(you('ve| have)? won|prize|lottery|refund (is )?(waiting|pending)|guaranteed returns?|double your money|claim your)\b",
            re.I,
        ),
    ),
    (
        "It has a link or asks you to call a number it gives.",
        re.compile(
            r"(https?://|www\.|bit\.ly|tinyurl|\b\S+\.(com|net|org|info|xyz|top|link)\b|call (us|this number|now))",
            re.I,
        ),
    ),
    (
        "It asks you to keep it secret or not tell your bank.",
        re.compile(
            r"\b(keep (this|it) (secret|confidential|between us)|don'?t tell|do not tell)\b", re.I
        ),
    ),
]


def scam_check(message: str) -> dict[str, Any]:
    found = [label for label, pattern in SIGNS if pattern.search(message)]
    advice = (
        "Don't reply, click links or pay. Contact the company yourself using a number from its "
        "official website or the back of your card."
    )
    summary = (
        f"I spotted {len(found)} warning sign{'s' if len(found) != 1 else ''}."
        if found
        else "I didn't spot the usual warning signs, but that doesn't mean it's safe."
    )
    return {"warning_signs": found, "summary": summary, "advice": advice}
