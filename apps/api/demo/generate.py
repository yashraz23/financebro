"""Deterministic demo data for the four made-up people in SPEC §1: Maya, Devon, Rosa and Walt.

`generate(persona, user_id, anchor)` is a pure function: the same inputs always give the same rows,
and a different user_id gives fresh ids with the same money story, so any persona can be cloned
for the public demo (SPEC §12 M8). Every name, merchant and amount is invented (SPEC §2 rule 7).

Each persona gets 90 days of history ending the day before `anchor` ("today"), plus upcoming
bills and income. Amounts are integer minor units; spending is negative (docs/DECISIONS.md D-007).
Shared expenses use totals that divide evenly between members; the real split rules (largest
remainder, SPEC §7.2) arrive with the money core in M1.
"""

import random
import uuid
from calendar import monthrange
from dataclasses import dataclass, field, fields
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from money.splits import split_equal

DEFAULT_SEED = 20261221
HISTORY_DAYS = 90
PERSONAS = ("maya", "devon", "rosa", "walt")
_NAMESPACE = uuid.UUID("0b5e7c1a-3f2d-4c8e-9a61-5d4f2e8b7c90")

Row = dict[str, Any]


@dataclass
class DemoData:
    """Rows per table, in an order that satisfies foreign keys when inserted top to bottom."""

    profile: Row = field(default_factory=dict)
    accounts: list[Row] = field(default_factory=list)
    balance_snapshots: list[Row] = field(default_factory=list)
    bills: list[Row] = field(default_factory=list)
    incomes: list[Row] = field(default_factory=list)
    groups: list[Row] = field(default_factory=list)
    group_members: list[Row] = field(default_factory=list)
    recurring_expenses: list[Row] = field(default_factory=list)
    recurring_expense_shares: list[Row] = field(default_factory=list)
    expenses: list[Row] = field(default_factory=list)
    expense_shares: list[Row] = field(default_factory=list)
    transactions: list[Row] = field(default_factory=list)
    bill_occurrences: list[Row] = field(default_factory=list)
    settlements: list[Row] = field(default_factory=list)

    def tables(self) -> list[tuple[str, list[Row]]]:
        return [(f.name, getattr(self, f.name)) for f in fields(self) if f.name != "profile"]


# ---------------------------------------------------------------------------------------------
# Date helpers (plain calendar arithmetic, no money)


def _clamp(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, monthrange(year, month)[1]))


def add_months(d: date, n: int, day: int | None = None) -> date:
    """Same day-of-month n months away, clamped to the month's last day (Jan 31 -> Feb 28)."""
    months = d.year * 12 + (d.month - 1) + n
    return _clamp(months // 12, months % 12 + 1, day or d.day)


def next_monthly(after: date, day: int) -> date:
    """First date strictly after `after` that falls on `day` of its month (clamped)."""
    candidate = _clamp(after.year, after.month, day)
    return candidate if candidate > after else add_months(candidate, 1, day)


def due_from(anchor: date, day: int) -> date:
    """Next due date on `day` of the month, counting the anchor day itself as upcoming.

    History ends the day before the anchor, so an event due on the anchor day belongs to the
    future; otherwise it would be in neither history nor the upcoming list.
    """
    return next_monthly(anchor - timedelta(days=1), day)


def local_today(persona: str, now: datetime) -> date:
    """The persona's own calendar date at instant `now` (seeding passes the real time)."""
    return now.astimezone(ZoneInfo(PERSONA_TIME_ZONES[persona])).date()


def _iso(d: date) -> str:
    return d.isoformat()


# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Spend:
    merchant: str
    category: str
    low: int
    high: int
    chance: float


class _Builder:
    def __init__(self, persona: str, user_id: uuid.UUID, anchor: date, seed: int, tz: str) -> None:
        self.persona = persona
        self.user_id = str(user_id)
        self.anchor = anchor
        self.start = anchor - timedelta(days=HISTORY_DAYS)  # first day of history
        # Seeded on purpose: demo data must be reproducible, not unpredictable.
        self.rng = random.Random(f"{seed}:{persona}")  # noqa: S311
        self.tz = ZoneInfo(tz)
        self.data = DemoData()
        self._counter = 0

    # ids and times -----------------------------------------------------------------------
    def new_id(self, kind: str) -> str:
        self._counter += 1
        return str(uuid.uuid5(_NAMESPACE, f"{self.user_id}:{self.persona}:{kind}:{self._counter}"))

    def at(self, day: date, hour: int, minute: int = 0) -> datetime:
        return datetime.combine(day, time(hour, minute), self.tz)

    def history(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range(HISTORY_DAYS)]

    def in_history(self, day: date) -> bool:
        return self.start <= day < self.anchor

    # rows -------------------------------------------------------------------------------
    def profile(self, **values: Any) -> None:
        self.data.profile = values

    def account(self, name: str, kind: str, currency: str, **extra: Any) -> str:
        account_id = self.new_id("account")
        self.data.accounts.append(
            {
                "id": account_id,
                "user_id": self.user_id,
                "name": name,
                "type": kind,
                "currency": currency,
                **extra,
            }
        )
        return account_id

    def txn(
        self,
        account_id: str,
        currency: str,
        day: date,
        amount_minor: int,
        kind: str,
        merchant: str | None = None,
        category: str | None = None,
        hour: int = 12,
        **extra: Any,
    ) -> str:
        txn_id = self.new_id("txn")
        self.data.transactions.append(
            {
                "id": txn_id,
                "user_id": self.user_id,
                "account_id": account_id,
                "amount_minor": amount_minor,
                "currency": currency,
                "kind": kind,
                "merchant": merchant,
                "category": category,
                "occurred_at": self.at(day, hour, self.rng.randrange(60)),
                "source": "demo",
                "status": "posted",
                **extra,
            }
        )
        return txn_id

    def transfer(
        self, from_id: str, to_id: str, currency: str, day: date, amount: int, label: str
    ) -> None:
        group = self.new_id("transfer")
        self.txn(
            from_id,
            currency,
            day,
            -amount,
            "transfer_out",
            label,
            "transfer",
            9,
            transfer_group_id=group,
        )
        self.txn(
            to_id,
            currency,
            day,
            amount,
            "transfer_in",
            label,
            "transfer",
            9,
            transfer_group_id=group,
        )

    def bill(
        self,
        name: str,
        kind: str,
        amount: int,
        currency: str,
        next_due: date,
        account_id: str,
        *,
        estimate: bool = False,
        autopay: bool = False,
        repeat: dict[str, Any] | None = None,
        card_account_id: str | None = None,
        pay_history: bool = True,
        merchant: str | None = None,
    ) -> str:
        """A monthly bill (unless `repeat` says otherwise), with its past payments in history."""
        bill_id = self.new_id("bill")
        self.data.bills.append(
            {
                "id": bill_id,
                "user_id": self.user_id,
                "name": name,
                "amount_minor": amount,
                "amount_is_estimate": estimate,
                "currency": currency,
                "type": kind,
                "repeat_rule": repeat
                or {"freq": "monthly", "interval": 1, "anchor_date": _iso(next_due)},
                "next_due_on": next_due,
                "autopay": autopay,
                "account_id": account_id,
                "card_account_id": card_account_id,
            }
        )
        if pay_history and repeat is None:
            k = 1
            while (due := add_months(next_due, -k)) >= self.start:
                if due >= self.anchor:  # due today: neither history nor upcoming
                    k += 1
                    continue
                paid = amount
                if estimate:  # variable bills (utilities) wander a little month to month
                    paid = max(0, amount + self.rng.randint(-amount // 8, amount // 8))
                txn_id = self.txn(
                    account_id, currency, due, -paid, "purchase", merchant or name, kind, 7
                )
                self.occurrence(bill_id, currency, due, paid, "paid", txn_id)
                k += 1
        self.occurrence(bill_id, currency, next_due, amount, "due", None)
        return bill_id

    def occurrence(
        self,
        bill_id: str,
        currency: str,
        due: date,
        amount: int | None,
        status: str,
        txn_id: str | None,
    ) -> None:
        self.data.bill_occurrences.append(
            {
                "id": self.new_id("occurrence"),
                "user_id": self.user_id,
                "bill_id": bill_id,
                "due_on": due,
                "amount_minor": amount,
                "currency": currency,
                "status": status,
                "paid_transaction_id": txn_id,
            }
        )

    def income(
        self,
        name: str,
        amount: int | None,
        currency: str,
        pattern: str,
        next_on: date | None,
        account_id: str,
        *,
        repeat: dict[str, Any] | None = None,
        confirmed: bool = False,
    ) -> None:
        self.data.incomes.append(
            {
                "id": self.new_id("income"),
                "user_id": self.user_id,
                "name": name,
                "amount_minor": amount,
                "currency": currency,
                "pattern": pattern,
                "repeat_rule": repeat,
                "next_on": next_on,
                "confirmed": confirmed,
                "account_id": account_id,
            }
        )

    def everyday_spending(
        self, account_id: str, currency: str, catalog: list[_Spend], days: list[date]
    ) -> None:
        for day in days:
            for item in catalog:
                if self.rng.random() < item.chance:
                    amount = self.rng.randint(item.low, item.high)
                    self.txn(
                        account_id,
                        currency,
                        day,
                        -amount,
                        "purchase",
                        item.merchant,
                        item.category,
                        self.rng.randint(8, 21),
                    )

    def opening_snapshot(self, account_id: str, target_end: int) -> None:
        """Snapshot at the start of history chosen so the balance on `anchor` is `target_end`."""
        moved = sum(
            t["amount_minor"] for t in self.data.transactions if t["account_id"] == account_id
        )
        currency = next(a["currency"] for a in self.data.accounts if a["id"] == account_id)
        self.data.balance_snapshots.append(
            {
                "id": self.new_id("snapshot"),
                "user_id": self.user_id,
                "account_id": account_id,
                "amount_minor": target_end - moved,
                "currency": currency,
                "as_of": self.at(self.start, 0),
                "source": "demo",
            }
        )

    # groups (members are guests: they have no login, SPEC §7.2) -----------------------------
    def group(self, name: str, kind: str, me: str, guests: list[str]) -> tuple[str, list[str]]:
        group_id = self.new_id("group")
        self.data.groups.append(
            {"id": group_id, "created_by": self.user_id, "name": name, "kind": kind}
        )
        member_ids = []
        for position, display_name in enumerate([me, *guests]):
            member_id = self.new_id("member")
            member_ids.append(member_id)
            self.data.group_members.append(
                {
                    "id": member_id,
                    "group_id": group_id,
                    "user_id": self.user_id if position == 0 else None,
                    "display_name": display_name,
                    "position": position,
                    "role": "owner" if position == 0 else "member",
                }
            )
        return group_id, member_ids

    def shared_expense(
        self,
        group_id: str,
        members: list[str],
        payer: str,
        description: str,
        total: int,
        currency: str,
        day: date,
        my_account: str | None,
    ) -> None:
        """Equal split by the money core (largest remainder, ties to the earlier seat). The
        persona (members[0]) added it."""
        expense_id = self.new_id("expense")
        self.data.expenses.append(
            {
                "id": expense_id,
                "group_id": group_id,
                "created_by": self.user_id,
                "created_by_member_id": members[0],
                "payer_member_id": payer,
                "description": description,
                "total_minor": total,
                "currency": currency,
                "split_method": "equal",
                "occurred_on": day,
            }
        )
        for member_id, share in zip(members, split_equal(total, len(members)), strict=True):
            self.data.expense_shares.append(
                {
                    "id": self.new_id("share"),
                    "group_id": group_id,
                    "expense_id": expense_id,
                    "member_id": member_id,
                    "amount_minor": share,
                }
            )
        if my_account is not None and payer == members[0]:  # I paid: it left my account
            self.txn(
                my_account,
                currency,
                day,
                -total,
                "purchase",
                description,
                "shared",
                18,
                expense_id=expense_id,
            )

    def settlement(
        self,
        group_id: str,
        from_member: str,
        to_member: str,
        amount: int,
        currency: str,
        day: date,
        my_account: str,
        note: str,
    ) -> None:
        self.data.settlements.append(
            {
                "id": self.new_id("settlement"),
                "group_id": group_id,
                "created_by": self.user_id,
                "created_by_member_id": to_member,  # the persona records what they received
                "from_member_id": from_member,
                "to_member_id": to_member,
                "amount_minor": amount,
                "currency": currency,
                "method_note": note,
                "occurred_on": day,
            }
        )
        self.txn(my_account, currency, day, amount, "settlement_in", note, "settlement", 20)

    def repeat(
        self,
        group_id: str,
        members: list[str],
        payer: str,
        description: str,
        total: int,
        currency: str,
        freq: str,
        anchor_date: date,
    ) -> None:
        """A repeating shared bill, split equally; its dates post when someone opens the group."""
        repeat_id = self.new_id("repeat")
        self.data.recurring_expenses.append(
            {
                "id": repeat_id,
                "group_id": group_id,
                "created_by": self.user_id,
                "created_by_member_id": members[0],
                "payer_member_id": payer,
                "description": description,
                "total_minor": total,
                "currency": currency,
                "split_method": "equal",
                "freq": freq,
                "anchor_date": anchor_date,
            }
        )
        for member_id, share in zip(members, split_equal(total, len(members)), strict=True):
            self.data.recurring_expense_shares.append(
                {
                    "id": self.new_id("repeat_share"),
                    "group_id": group_id,
                    "recurring_id": repeat_id,
                    "member_id": member_id,
                    "amount_minor": share,
                }
            )


# ---------------------------------------------------------------------------------------------
# Personas


def _maya(b: _Builder) -> None:
    """Student, part-time job, three roommates, tuition plan. Matches the SPEC §8 board."""
    usd = "USD"
    b.profile(
        country="US",
        home_currency=usd,
        time_zone="America/Chicago",
        income_pattern="regular",
        help_first="splits",
        buffer_minor=10000,
    )
    checking = b.account("Everyday checking", "checking", usd)
    cash = b.account("Cash", "cash", usd)
    a = b.anchor

    # Paid every two weeks; the next paychecks land 11 and 25 days from today (SPEC §8 board).
    next_pay = a + timedelta(days=11)
    b.income(
        "Paycheck: Hillside Bookshop",
        62000,
        usd,
        "regular",
        next_pay,
        checking,
        repeat={"freq": "biweekly", "interval": 1, "anchor_date": _iso(next_pay)},
    )
    pay = next_pay - timedelta(days=14)
    while pay >= b.start:
        if pay < a:
            b.txn(checking, usd, pay, 62000, "income", "Hillside Bookshop", "paycheck", 6)
        pay -= timedelta(days=14)

    b.bill("Tunebox Music", "subscription", 699, usd, a + timedelta(days=2), checking, autopay=True)
    b.bill("Rent (my share)", "housing", 90000, usd, a + timedelta(days=9), checking)
    b.bill(
        "Tuition payment plan",
        "education",
        12500,
        usd,
        a + timedelta(days=26),  # after the second paycheck, so the board matches SPEC §8
        checking,
        autopay=True,
    )
    b.bill(
        "Phone",
        "utilities",
        3500,
        usd,
        a + timedelta(days=24),
        checking,
        autopay=True,
        merchant="Brightwave Mobile",
    )

    days = b.history()
    b.everyday_spending(
        checking,
        usd,
        [
            _Spend("Corner Grocer", "groceries", 1200, 3800, 0.45),
            _Spend("Bean There Cafe", "coffee", 350, 650, 0.45),
            _Spend("Metro Transit", "transport", 250, 250, 0.50),
            _Spend("Noodle Nook", "eating out", 1100, 1800, 0.15),
            _Spend("PageTurner Books", "books", 800, 2400, 0.04),
        ],
        days,
    )
    # Weekly cash for the farmers market.
    for day in days[::7]:
        b.transfer(checking, cash, usd, day, 4000, "ATM withdrawal")
        b.txn(
            cash,
            usd,
            day + timedelta(days=1),
            -b.rng.randint(1500, 3500),
            "purchase",
            "Saturday Farmers Market",
            "groceries",
            10,
        )

    group_id, (me, priya, jordan, sam) = b.group(
        "Maple St flat", "roommates", "Maya", ["Priya", "Jordan", "Sam"]
    )
    members = [me, priya, jordan, sam]
    for k in range(1, 4):
        internet_day, power_day = add_months(a, -k, 3), add_months(a, -k, 12)
        if b.in_history(internet_day):
            b.shared_expense(
                group_id, members, me, "Internet (Fiberline)", 6000, usd, internet_day, checking
            )
        if b.in_history(power_day):
            b.shared_expense(group_id, members, priya, "Electricity", 8400, usd, power_day, None)
    b.shared_expense(
        group_id, members, me, "Cleaning supplies", 3200, usd, a - timedelta(days=20), checking
    )
    b.shared_expense(
        group_id, members, jordan, "Pizza night", 4800, usd, a - timedelta(days=6), None
    )
    b.settlement(
        group_id, priya, me, 1500, usd, a - timedelta(days=15), checking, "Priya paid back internet"
    )
    # From this month on, the internet bill repeats on the 3rd (the earlier months were typed in).
    b.repeat(
        group_id, members, me, "Internet (Fiberline)", 6000, usd, "monthly", add_months(a, 0, 3)
    )
    _ = sam

    b.opening_snapshot(checking, 114000)  # about $1,140 today, as on the SPEC §8 board
    b.opening_snapshot(cash, 0)  # spent at the market; the Runway shows about $1,140 in total


def _card_cycle_payments(
    b: _Builder,
    checking: str,
    card: str,
    currency: str,
    close_day: int,
    due_day: int,
    opening_statement: int,
) -> int:
    """Pays each closed statement on its due date. Returns the latest closed, unpaid statement.

    The statement closes on `close_day`; the payment is due on `due_day` of the following month.
    `opening_statement` is what the card owed when history begins.
    """
    purchases = [
        (t["occurred_at"].date(), -t["amount_minor"])
        for t in b.data.transactions
        if t["account_id"] == card and t["kind"] == "purchase"
    ]

    def cycle_total(close: date) -> int:
        prev_close = add_months(close, -1, close_day)
        if close < b.start:
            return opening_statement
        return sum(amount for day, amount in purchases if prev_close < day <= close)

    due = next_monthly(b.start - timedelta(days=1), due_day)
    while due < b.anchor:
        close = add_months(due, -1, close_day)
        if close >= b.start or add_months(close, 1, close_day) >= b.start:
            amount = cycle_total(close)
            if amount > 0:
                b.transfer(checking, card, currency, due, amount, "Card payment")
        due = add_months(due, 1, due_day)
    last_close = add_months(due, -1, close_day)
    if last_close >= b.anchor:  # the next statement hasn't closed yet; the last one is paid
        return 0
    return cycle_total(last_close)


def _devon(b: _Builder) -> None:
    """Salaried parent: mortgage, childcare, two credit cards, shares costs with a partner."""
    usd = "USD"
    b.profile(
        country="US",
        home_currency=usd,
        time_zone="America/New_York",
        income_pattern="regular",
        help_first="bills",
        buffer_minor=50000,
    )
    a = b.anchor
    checking = b.account("Joint checking", "checking", usd)
    savings = b.account("Rainy day savings", "savings", usd)
    everyday = b.account(
        "Everyday card", "credit_card", usd, statement_close_day=20, payment_due_day=15
    )
    travel = b.account("Travel card", "credit_card", usd, statement_close_day=5, payment_due_day=1)

    # Salary on the 15th and the last day of each month.
    pay_days = sorted(
        {_clamp(d.year, d.month, 15) for d in b.history()}
        | {_clamp(d.year, d.month, 31) for d in b.history()}
    )
    for day in pay_days:
        if b.start <= day < a:
            b.txn(checking, usd, day, 245000, "income", "Arden Logistics payroll", "paycheck", 6)
    next_pay = min(d for d in (due_from(a, 15), due_from(a, 31)))
    b.income(
        "Salary: Arden Logistics",
        245000,
        usd,
        "regular",
        next_pay,
        checking,
        repeat={"freq": "semimonthly", "days": [15, 31]},
    )

    b.bill(
        "Mortgage",
        "housing",
        185000,
        usd,
        due_from(a, 1),
        checking,
        autopay=True,
        merchant="Keystone Home Loans",
    )
    b.bill("Childcare: Little Acorns", "childcare", 120000, usd, due_from(a, 5), checking)
    b.bill(
        "Electricity",
        "utilities",
        14200,
        usd,
        due_from(a, 22),
        checking,
        estimate=True,
        merchant="Valley Power",
    )
    b.bill("Water", "utilities", 5500, usd, due_from(a, 10), checking, estimate=True)
    b.bill("Internet", "utilities", 7000, usd, due_from(a, 12), checking, autopay=True)
    b.bill(
        "Car insurance",
        "insurance",
        16000,
        usd,
        due_from(a, 18),
        checking,
        autopay=True,
        merchant="Steadfast Auto Insurance",
    )
    b.bill("Streamly", "subscription", 1599, usd, due_from(a, 7), checking, autopay=True)

    days = b.history()
    b.everyday_spending(
        everyday,
        usd,
        [
            _Spend("Greenleaf Market", "groceries", 4000, 16000, 0.40),
            _Spend("QuickFuel", "fuel", 3500, 6500, 0.18),
            _Spend("Little Sprouts Shop", "kids", 1500, 6000, 0.08),
            _Spend("CarePoint Pharmacy", "health", 800, 3500, 0.06),
            _Spend("Taco Junction", "eating out", 2500, 6000, 0.12),
        ],
        days,
    )
    b.everyday_spending(
        travel,
        usd,
        [
            _Spend("Skyway Air", "travel", 18000, 42000, 0.01),
            _Spend("Harborview Hotel", "travel", 12000, 26000, 0.015),
        ],
        days,
    )
    b.everyday_spending(
        checking,
        usd,
        [
            _Spend("Corner Bakery Co", "eating out", 600, 1400, 0.10),
        ],
        days,
    )

    everyday_statement = _card_cycle_payments(b, checking, everyday, usd, 20, 15, 182000)
    travel_statement = _card_cycle_payments(b, checking, travel, usd, 5, 1, 0)
    for acc, statement in ((everyday, everyday_statement), (travel, travel_statement)):
        next(x for x in b.data.accounts if x["id"] == acc)["statement_balance_minor"] = statement
    b.bill(
        "Everyday card payment",
        "card_payment",
        everyday_statement,
        usd,
        due_from(a, 15),
        checking,
        card_account_id=everyday,
        pay_history=False,
    )
    b.bill(
        "Travel card payment",
        "card_payment",
        travel_statement,
        usd,
        due_from(a, 1),
        checking,
        card_account_id=travel,
        pay_history=False,
    )

    for k in range(1, 4):  # a monthly move to savings
        if b.in_history(day := add_months(a, -k, 16)):
            b.transfer(checking, savings, usd, day, 30000, "Monthly savings")

    group_id, (me, alex) = b.group("Home", "couple", "Devon", ["Alex"])
    b.shared_expense(
        group_id, [me, alex], me, "Weekly groceries", 18000, usd, a - timedelta(days=12), checking
    )
    b.shared_expense(
        group_id, [me, alex], alex, "Date night", 9600, usd, a - timedelta(days=9), None
    )
    b.shared_expense(
        group_id, [me, alex], me, "Kids' winter shoes", 7000, usd, a - timedelta(days=4), checking
    )

    b.opening_snapshot(checking, 412000)
    b.opening_snapshot(savings, 640000)
    b.opening_snapshot(everyday, -(everyday_statement + _open_cycle(b, everyday, 20)))
    b.opening_snapshot(travel, -(travel_statement + _open_cycle(b, travel, 5)))


def _open_cycle(b: _Builder, card: str, close_day: int) -> int:
    """Purchases since the last statement closed (not billed yet)."""
    last_close = add_months(next_monthly(b.anchor - timedelta(days=1), close_day), -1, close_day)
    if last_close >= b.anchor:
        last_close = add_months(last_close, -1, close_day)
    return sum(
        -t["amount_minor"]
        for t in b.data.transactions
        if t["account_id"] == card
        and t["kind"] == "purchase"
        and t["occurred_at"].date() > last_close
    )


def _next_estimated_tax_due(on_or_after: date) -> date:
    """US federal estimated tax due dates: Jan 15, Apr 15, Jun 15, Sep 15 (SPEC §7.6)."""
    for year in (on_or_after.year, on_or_after.year + 1):
        for month in (1, 4, 6, 9):
            due = date(year, month, 15)
            if due >= on_or_after:
                return due
    raise AssertionError("unreachable")


def _rosa(b: _Builder) -> None:
    """Freelancer: paid irregularly, sets money aside for taxes."""
    usd = "USD"
    b.profile(
        country="US",
        home_currency=usd,
        time_zone="America/Los_Angeles",
        income_pattern="varies",
        help_first="taxes",
        buffer_minor=30000,
    )
    a = b.anchor
    checking = b.account("Business checking", "checking", usd)
    tax = b.account("Tax set-aside", "savings", usd)

    clients = ["Brightline Studio", "Northwind Co-op", "Juniper Health", "Fieldnote Press"]
    day = b.start + timedelta(days=b.rng.randint(2, 8))
    while day < a:
        amount = b.rng.randrange(90000, 320000, 500)
        client = b.rng.choice(clients)
        b.txn(checking, usd, day, amount, "income", client, "client payment", 11)
        b.transfer(checking, tax, usd, day, amount // 4, "Tax set-aside (25%)")
        day += timedelta(days=b.rng.randint(9, 19))

    b.income(
        "Invoice 1042: Brightline Studio",
        180000,
        usd,
        "one_time",
        a + timedelta(days=12),
        checking,
        confirmed=True,
    )
    b.income(
        "Invoice 1043: Northwind Co-op",
        240000,
        usd,
        "one_time",
        a + timedelta(days=20),
        checking,
        confirmed=False,
    )
    b.income("Client work (varies)", None, usd, "irregular", None, checking)

    b.bill("Rent", "housing", 145000, usd, due_from(a, 1), checking)
    b.bill("Health insurance", "insurance", 38000, usd, due_from(a, 5), checking, autopay=True)
    b.bill("Canvasly Pro", "subscription", 5499, usd, due_from(a, 9), checking, autopay=True)
    b.bill("Cloudcrate storage", "subscription", 999, usd, due_from(a, 21), checking, autopay=True)
    b.bill("Phone", "utilities", 4500, usd, due_from(a, 17), checking, autopay=True)
    b.bill(
        "Federal estimated tax",
        "tax",
        210000,
        usd,
        _next_estimated_tax_due(a),
        tax,
        estimate=True,
        repeat={"freq": "yearly", "dates": ["01-15", "04-15", "06-15", "09-15"]},
    )

    b.everyday_spending(
        checking,
        usd,
        [
            _Spend("Hive Desk coworking", "work", 2500, 2500, 0.15),
            _Spend("Bean There Cafe", "coffee", 400, 900, 0.45),
            _Spend("Corner Grocer", "groceries", 1500, 7000, 0.25),
            _Spend("Ferry Street Diner", "eating out", 1400, 3200, 0.10),
        ],
        b.history(),
    )

    b.opening_snapshot(checking, 286000)
    b.opening_snapshot(tax, 418000)


def _walt(b: _Builder) -> None:
    """Retired: fixed monthly income, medical bills, prefers large text."""
    eur = "EUR"
    b.profile(
        country="IE",
        home_currency=eur,
        time_zone="Europe/Dublin",
        income_pattern="fixed",
        help_first="bills",
        buffer_minor=20000,
    )
    a = b.anchor
    current = b.account("Current account", "checking", eur)
    savings = b.account("Savings", "savings", eur)

    for name, payer, amount, dom in (
        ("State pension", "State pension office", 128000, 1),
        ("Workplace pension", "Marlowe Pension Trust", 87000, 25),
    ):
        nxt = due_from(a, dom)
        b.income(
            name,
            amount,
            eur,
            "fixed",
            nxt,
            current,
            repeat={"freq": "monthly", "interval": 1, "anchor_date": _iso(nxt)},
        )
        k = 1
        while (paid_on := add_months(nxt, -k)) >= b.start:
            if paid_on < a:
                b.txn(current, eur, paid_on, amount, "income", payer, "pension", 6)
            k += 1

    b.bill("Home insurance", "insurance", 4200, eur, due_from(a, 3), current, autopay=True)
    b.bill(
        "Prescriptions",
        "medical",
        3800,
        eur,
        due_from(a, 8),
        current,
        merchant="Riverside Chemist",
    )
    b.bill("Newspaper", "subscription", 1599, eur, due_from(a, 11), current, autopay=True)
    b.bill(
        "Electricity",
        "utilities",
        9500,
        eur,
        due_from(a, 14),
        current,
        estimate=True,
        merchant="Shannon Energy",
    )
    b.bill("Phone and broadband", "utilities", 4900, eur, due_from(a, 19), current, autopay=True)
    b.bill("Physiotherapy", "medical", 6000, eur, due_from(a, 27), current)

    b.everyday_spending(
        current,
        eur,
        [
            _Spend("Harbour Grocers", "groceries", 1200, 4500, 0.35),
            _Spend("Teapot Corner", "coffee", 350, 700, 0.30),
            _Spend("Greenfingers Garden Centre", "garden", 900, 3500, 0.05),
            _Spend("Riverside Chemist", "health", 600, 2200, 0.06),
        ],
        b.history(),
    )

    b.opening_snapshot(current, 213000)
    b.opening_snapshot(savings, 1850000)


_PERSONA_BUILDERS = {"maya": _maya, "devon": _devon, "rosa": _rosa, "walt": _walt}
PERSONA_TIME_ZONES = {
    "maya": "America/Chicago",
    "devon": "America/New_York",
    "rosa": "America/Los_Angeles",
    "walt": "Europe/Dublin",
}


def generate(persona: str, user_id: uuid.UUID, anchor: date, seed: int = DEFAULT_SEED) -> DemoData:
    """All rows for one persona. Pure: same inputs, same rows."""
    if persona not in _PERSONA_BUILDERS:
        raise ValueError(f"unknown persona {persona!r}; choose from {PERSONAS}")
    builder = _Builder(persona, user_id, anchor, seed, PERSONA_TIME_ZONES[persona])
    _PERSONA_BUILDERS[persona](builder)
    return builder.data


def generate_test_pair(a_id: uuid.UUID, b_id: uuid.UUID, anchor: date) -> tuple[DemoData, DemoData]:
    """Two small test users who share one group, for the isolation tests and manual checks."""
    a = _Builder("test_a", a_id, anchor, DEFAULT_SEED, "UTC")
    b = _Builder("test_b", b_id, anchor, DEFAULT_SEED, "UTC")
    for builder, label in ((a, "A"), (b, "B")):
        checking = builder.account(f"Test {label} checking", "checking", "USD")
        builder.txn(
            checking,
            "USD",
            anchor - timedelta(days=3),
            -1234,
            "purchase",
            f"Test shop {label}",
            "groceries",
        )
        builder.bill(
            f"Test bill {label}",
            "other",
            5000,
            "USD",
            anchor + timedelta(days=5),
            checking,
            pay_history=False,
        )
        builder.opening_snapshot(checking, 100000)
    group_id, members = a.group("Test group", "other", "Test A", [])
    b_member = a.new_id("member")
    a.data.group_members.append(
        {
            "id": b_member,
            "group_id": group_id,
            "user_id": str(b_id),
            "display_name": "Test B",
            "position": 1,
            "role": "member",
        }
    )
    a.shared_expense(
        group_id,
        [members[0], b_member],
        members[0],
        "Shared test expense",
        2000,
        "USD",
        anchor - timedelta(days=2),
        None,
    )
    return a.data, b.data
