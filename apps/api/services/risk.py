"""Risk checks (SPEC §7.7; DECISIONS D-024). Separate checks, each with its reason. No score.

All code, in the person's own session, counting money exactly as the Runway does: everyday spending
is purchases and refunds on checking, cash and cards, only the person's share of a shared expense,
without one-offs they excluded or payments of their bills. Averages use the history that actually
exists, and a check without enough of it says so ("unknown") instead of guessing (rule 8). The
cutoffs live in config/risk.yaml and are called the app's rule of thumb, never a standard.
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
from money.ledger import Account, is_everyday_spend, spend_amount
from money.schedule import ScheduleError, occurrences, parse_rule
from pipelines.inbox.dedupe import normalize_merchant
from pipelines.night_watch.text import money
from services.runway import build_runway, load_inputs

Status = Literal["ok", "flag", "unknown"]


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


def _per_month(rule: Any, amount: int, today: Any) -> float:
    """A bill's average monthly cost, counting its real dates over a year (semimonthly, every
    2 months, a yearly bill with two dates...)."""
    if not isinstance(rule, dict):
        return 0.0
    try:
        parsed = parse_rule(rule)
    except ScheduleError:
        return 0.0
    if parsed is None:
        return 0.0
    return amount * len(occurrences(parsed, today, today + timedelta(days=364))) / 12


@dataclass(frozen=True)
class _Spend:
    id: str
    merchant: str | None
    category: str
    amount: int  # spending, positive (a refund is negative)
    currency: str
    at: datetime


def _spending(db: Session, now: datetime, days: int) -> tuple[list[_Spend], Any]:
    since = now - timedelta(days=days)
    inputs = load_inputs(db, now, since)
    accounts = {a.id: a for a in inputs.accounts}
    extra = {
        str(r.id): (r.merchant, r.category or "other")
        for r in db.execute(
            text("select id, merchant, category from public.transactions where occurred_at >= :s"),
            {"s": since},
        )
    }
    out = []
    for t in inputs.transactions:
        acct = accounts.get(t.account_id)
        if acct is None or t.occurred_at < since or t.id in inputs.bill_payment_ids:
            continue
        if t.status != "posted" or not is_everyday_spend(
            t, Account(acct.id, acct.type, acct.currency)
        ):
            continue
        merchant, category = extra.get(t.id, (None, "other"))
        out.append(
            _Spend(
                t.id,
                merchant,
                category,
                spend_amount(t, inputs.my_shares),
                t.currency,
                t.occurred_at,
            )
        )
    return out, inputs


def run_checks(db: Session, now: datetime | None = None) -> list[Check]:
    now = now or datetime.now(UTC)
    cfg = config()
    runway = build_runway(load_inputs(db, now))
    cur = runway["currency"]
    today = now.date()
    out: list[Check] = []

    # 1. Overdraft
    st = runway["status"]
    overdraft_rule = _rule("your Runway shows Tight or Trouble.")
    if not runway.get("balance_updated_at") or not cur:
        out.append(
            Check(
                "overdraft",
                "Overdraft",
                "unknown",
                "Add a balance so the Runway can look ahead.",
                overdraft_rule,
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
                "overdraft", "Overdraft", "flag" if st != "clear" else "ok", reason, overdraft_rule
            )
        )

    lookback = cfg["lookback_days"]
    spends, inputs = _spending(db, now, lookback)
    mine = [s for s in spends if s.currency == cur]
    start = inputs.history_start
    span_days = min(lookback, (today - start).days) if start else 0
    months = span_days / 30 if span_days else 0
    income = int(
        db.execute(
            text(
                "select coalesce(sum(amount_minor), 0) from public.transactions where currency = :c"
                " and kind = 'income' and status = 'posted' and occurred_at >= :s"
            ),
            {"c": cur, "s": now - timedelta(days=lookback)},
        ).scalar_one()
        or 0
    )
    first_income = db.execute(
        text(
            "select min(occurred_at) from public.transactions where kind = 'income' and status = 'posted'"
        )
    ).scalar_one_or_none()
    income_months = min(lookback, (now - first_income).days) / 30 if first_income else 0
    bills = (
        db.execute(
            text(
                "select name, type, amount_minor, currency, repeat_rule, next_due_on, card_account_id"
                " from public.bills where archived_at is null"
            )
        )
        .mappings()
        .all()
    )
    own = [b for b in bills if b["currency"] == cur]
    unknown_amount = [b["name"] for b in own if b["amount_minor"] is None and b["repeat_rule"]]
    # Card spending is already in everyday spending, so card bills aren't counted again.
    monthly_bills = sum(
        _per_month(b["repeat_rule"], b["amount_minor"] or 0, today)
        for b in own
        if b["type"] != "card_payment"
    )

    # 2. Emergency cushion
    need = cfg["emergency_cushion_months"]
    cushion_rule = _rule(f"savings cover at least {need} month of spending and bills.")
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
    if not cur or span_days < cfg["min_history_days"]:
        out.append(
            Check(
                "cushion",
                "Emergency cushion",
                "unknown",
                "Not enough spending history yet.",
                cushion_rule,
            )
        )
    elif unknown_amount:
        out.append(
            Check(
                "cushion",
                "Emergency cushion",
                "unknown",
                f"Add the amount for {', '.join(unknown_amount[:3])} first.",
                cushion_rule,
            )
        )
    else:
        essentials = sum(s.amount for s in mine) / months + monthly_bills
        cover = savings / essentials if essentials > 0 else 0
        out.append(
            Check(
                "cushion",
                "Emergency cushion",
                "flag" if cover < need else "ok",
                f"Savings of {money(savings, cur)} cover about {cover:.1f} months of your usual spending and bills.",
                cushion_rule,
            )
        )

    # 3. Housing load
    share = cfg["housing_share"]
    housing_rule = _rule(f"rent or mortgage stays under {share:.0%} of income.")
    housing_bills = [b for b in own if b["type"] == "housing"]
    housing = sum(
        _per_month(b["repeat_rule"], b["amount_minor"] or 0, today) for b in housing_bills
    )
    if not housing_bills:
        out.append(
            Check(
                "housing",
                "Housing cost",
                "unknown",
                "No rent or mortgage bill added.",
                housing_rule,
            )
        )
    elif any(b["amount_minor"] is None for b in housing_bills):
        out.append(
            Check(
                "housing",
                "Housing cost",
                "unknown",
                "Add the amount of your rent or mortgage first.",
                housing_rule,
            )
        )
    elif income <= 0 or income_months * 30 < cfg["min_history_days"]:
        out.append(
            Check(
                "housing", "Housing cost", "unknown", "Not enough income history yet.", housing_rule
            )
        )
    else:
        ratio = housing / (income / income_months)
        out.append(
            Check(
                "housing",
                "Housing cost",
                "flag" if ratio > share else "ok",
                f"Housing is about {ratio:.0%} of your average monthly income.",
                housing_rule,
            )
        )

    # 4. Card balances: more charged than paid off, month after month
    n = cfg["card_growth_months"]
    cards_rule = _rule(f"no card balance grows {n} months in a row.")
    rows = db.execute(
        text(
            "select a.id, a.name, date_trunc('month', t.occurred_at) as m,"
            " sum(case when t.kind in ('purchase', 'refund') then -t.amount_minor else 0 end) as charged,"
            " sum(case when t.kind = 'transfer_in' then t.amount_minor else 0 end) as paid"
            " from public.transactions t join public.accounts a on a.id = t.account_id"
            " where a.type = 'credit_card' and a.archived_at is null and t.status = 'posted'"
            " and t.occurred_at >= date_trunc('month', cast(:now as timestamptz)) - make_interval(months => :n)"
            " and t.occurred_at < date_trunc('month', cast(:now as timestamptz))"
            " group by 1, 2, 3 order by 1, 3"
        ),
        {"n": n, "now": now},
    ).all()
    # A card bill marked paid in the app (its payment is linked to the bill) pays the card down.
    paid_bills = db.execute(
        text(
            "select b.card_account_id as card, date_trunc('month', o.due_on) as m, sum(o.amount_minor) as paid"
            " from public.bill_occurrences o join public.bills b on b.id = o.bill_id"
            " where b.type = 'card_payment' and b.card_account_id is not null and o.status = 'paid'"
            " group by 1, 2"
        )
    ).all()
    bill_paid = {(str(r.card), r.m): int(r.paid or 0) for r in paid_bills}
    by_card: dict[str, list[tuple[int, int]]] = defaultdict(list)
    names: dict[str, str] = {}
    for r in rows:
        names[str(r.id)] = r.name
        by_card[str(r.id)].append(
            (int(r.charged), int(r.paid) + bill_paid.get((str(r.id), r.m), 0))
        )
    growing = [
        names[c]
        for c, months_ in by_card.items()
        if len(months_) >= n and all(charged > paid for charged, paid in months_[-n:])
    ]
    any_payment_signal = any(paid > 0 for months_ in by_card.values() for _, paid in months_)
    if not by_card:
        out.append(
            Check(
                "cards",
                "Card balances",
                "unknown",
                "No card activity in recent months.",
                cards_rule,
            )
        )
    elif growing and not any_payment_signal:
        out.append(
            Check(
                "cards",
                "Card balances",
                "unknown",
                "No card payments are recorded, so this can't be told yet.",
                cards_rule,
            )
        )
    else:
        out.append(
            Check(
                "cards",
                "Card balances",
                "flag" if growing else "ok",
                f"{', '.join(growing)}: more charged than paid for {n} months in a row."
                if growing
                else "No card balance has grown month after month.",
                cards_rule,
            )
        )

    # 5. Tax set-aside
    tax_rule = _rule("self-employed income has a tax payment planned.")
    pattern = db.execute(text("select income_pattern from public.profiles")).scalar_one_or_none()
    planned = any(
        b["type"] == "tax" and (b["repeat_rule"] or b["next_due_on"] >= today) for b in bills
    )
    if pattern is None:
        out.append(
            Check(
                "tax",
                "Tax set-aside",
                "unknown",
                "Tell us how you're paid to check this.",
                tax_rule,
            )
        )
    elif pattern != "varies":
        out.append(
            Check(
                "tax",
                "Tax set-aside",
                "ok",
                "Your income isn't marked as self-employed or varying.",
                tax_rule,
            )
        )
    else:
        out.append(
            Check(
                "tax",
                "Tax set-aside",
                "ok" if planned else "flag",
                "A tax payment is planned."
                if planned
                else "Your income varies, and no tax payment is planned. Self-employed people usually pay estimated tax.",
                tax_rule,
            )
        )

    # 6. Price creep: a subscription that charged more than last time
    creep_rule = _rule("a subscription doesn't go up.")
    subs = [b["name"] for b in bills if b["type"] == "subscription"]
    series: dict[str, list[_Spend]] = defaultdict(list)
    for s in spends:
        if s.merchant and s.amount > 0:
            series[normalize_merchant(s.merchant)].append(s)
    from pipelines.inbox.dedupe import similar_merchant

    creep = []
    for key, items in series.items():
        if (
            not key
            or len(items) < 3
            or not any(similar_merchant(items[-1].merchant, n_) for n_ in subs)
        ):
            continue
        items.sort(key=lambda x: x.at)
        a, b = items[-2], items[-1]
        steady = all(x.amount == items[-3].amount for x in items[-3:-1])
        if (
            steady
            and 25 <= (b.at - a.at).days <= 35
            and b.amount > a.amount
            and a.currency == b.currency
        ):
            creep.append(
                f"{b.merchant} went from {money(a.amount, a.currency)} to {money(b.amount, b.currency)}"
            )
    if not subs:
        out.append(
            Check(
                "price_creep",
                "Price creep",
                "unknown",
                "No subscriptions added as bills.",
                creep_rule,
            )
        )
    else:
        out.append(
            Check(
                "price_creep",
                "Price creep",
                "flag" if creep else "ok",
                "; ".join(creep[:3]) + "."
                if creep
                else "None of your subscriptions went up since last time.",
                creep_rule,
            )
        )

    # 7. Double charge
    hours = cfg["double_charge_hours"]
    doubles = []
    recent = sorted(
        (s for s in spends if s.at >= now - timedelta(days=30) and s.amount > 0), key=lambda x: x.at
    )
    for i, a in enumerate(recent):
        for b in recent[i + 1 :]:
            if (b.at - a.at) > timedelta(hours=hours):
                break
            if (
                a.merchant
                and normalize_merchant(a.merchant) == normalize_merchant(b.merchant)
                and a.amount == b.amount
                and a.currency == b.currency
            ):
                doubles.append(f"{a.merchant} {money(a.amount, a.currency)} twice on {a.at.date()}")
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

    # 8. Unusual spend: a category's last 7 days against its weekly average over the 8 weeks before
    ratio = cfg["unusual_spend_ratio"]
    floors = cfg["unusual_spend_min_minor"]
    floor = floors.get(cur) if cur else None
    week_start = now - timedelta(days=7)
    base_start = week_start - timedelta(weeks=8)
    unusual_rule = _rule(
        f"a category over {ratio:g}x its usual week"
        + (
            f", and {money(floor, cur)} more, is worth a look."
            if floor and cur
            else ", is worth a look."
        )
    )
    if not cur or not start or (today - start).days < 63:
        out.append(
            Check(
                "unusual_spend",
                "Unusual spending",
                "unknown",
                "Not enough spending history yet (8 weeks).",
                unusual_rule,
            )
        )
    else:
        week: dict[str, int] = defaultdict(int)
        base: dict[str, int] = defaultdict(int)
        for s in mine:
            if s.at >= week_start:
                week[s.category] += s.amount
            elif s.at >= base_start:
                base[s.category] += s.amount
        unusual = []
        for cat, spent in week.items():
            avg = base.get(cat, 0) / 8
            if avg > 0 and spent > ratio * avg and (floor is None or spent - avg >= floor):
                unusual.append(
                    f"{cat}: {money(spent, cur)} this week vs about {money(int(avg), cur)} usually"
                )
        out.append(
            Check(
                "unusual_spend",
                "Unusual spending",
                "flag" if unusual else "ok",
                "; ".join(unusual[:3]) + "."
                if unusual
                else "Spending looks like your usual weeks.",
                unusual_rule,
            )
        )
    return out


def as_dicts(checks: list[Check]) -> list[dict[str, str]]:
    return [asdict(c) for c in checks]


# ---- Scam check: warning signs only, never "safe" ------------------------------------------------

SIGNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "It rushes you (act now, pay now, final notice, today only).",
        re.compile(
            r"\b(urgent|immediately|act now|pay now|within \d+ ?(hours?|minutes?|days?)|final (notice|warning)|right away|expires? (today|soon)|suspended|on hold|last chance|today only)\b",
            re.I,
        ),
    ),
    (
        "It asks for gift cards, crypto, a wire transfer or a payment app.",
        re.compile(
            r"\b(gift ?cards?|itunes|google play|steam card|bitcoin|crypto|usdt|wire (transfer|money)|western union|moneygram|zelle|venmo|cash ?app|paypal friends)\b",
            re.I,
        ),
    ),
    (
        "It asks for a code, password, PIN or your full card or account number.",
        re.compile(
            r"\b(verification code|one[- ]time (code|password)|otp|password|pin\b|security code|cvv|card number|account number|routing number|social security|ssn|login details)\b",
            re.I,
        ),
    ),
    (
        "It claims to be a bank, the IRS, police, a toll road, a delivery or a big company.",
        re.compile(
            r"\b(irs|internal revenue|bank|fraud (department|team)|police|sheriff|usps|ups|fedex|dhl|toll|e-?zpass|sunpass|fastrak|dmv|amazon|apple|microsoft|netflix|paypal|chase|wells fargo|bank of america|citi|capital one|medicare|social security administration)\b",
            re.I,
        ),
    ),
    (
        "It threatens arrest, fines, fees or a closed account.",
        re.compile(
            r"\b(arrest|warrant|lawsuit|legal action|penalt(y|ies)|fines?|late fees?|unpaid|overdue|account (will be )?(closed|locked|frozen|suspended))\b",
            re.I,
        ),
    ),
    (
        "It promises a prize, refund, job or easy money.",
        re.compile(
            r"\b(you('ve| have)? won|winner|prize|lottery|refund|reimburse|guaranteed returns?|double your money|claim your|easy money|work from home|mystery shopper)\b",
            re.I,
        ),
    ),
    (
        "It has a link or a number to call or text back.",
        re.compile(
            r"(https?://|www\.|\b[\w-]+(?:\.[\w-]+)+/\S*|\b[\w-]+\.(?:[a-z]{2,24})\b(?!\.\d)|\bcall (us|this number|now|back)|\btext (back|stop|yes)|\breply (yes|y|1)\b)",
            re.I,
        ),
    ),
    (
        "It asks you to keep it secret, or comes from a new number.",
        re.compile(
            r"\b(keep (this|it) (secret|confidential|between us)|don'?t tell|do not tell|new (phone )?number|lost my phone)\b",
            re.I,
        ),
    ),
    (
        "It asks you to deposit a check or send money back.",
        re.compile(
            r"\b(deposit (the|this|a) (check|cheque)|send (back|the rest|the difference)|overpa(id|yment)|refund the difference)\b",
            re.I,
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
        else "No signs from my list, but scams change all the time: that doesn't make it safe."
    )
    return {"warning_signs": found, "summary": summary, "advice": advice}
