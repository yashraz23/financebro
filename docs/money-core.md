# Money core contract (`apps/api/money`)

The functions every money number in the app comes from (SPEC §2 rule 1). Pure Python: no I/O, no
network, no clock (callers pass `today`), no AI. Money is an `int` count of minor units plus an
ISO 4217 code (SPEC §2 rule 2). FX rates are `decimal.Decimal`. Rules come from SPEC v2.2 §6,
§7.2 and §7.4 and docs/DECISIONS.md D-009. Errors are `ValueError` subclasses unless noted.

## `money.currency`

- `minor_unit_exponent(code: str) -> int`: USD 2, JPY 0, KWD 3; unknown codes raise
  `UnknownCurrencyError`.

## `money.parse` (SPEC §7.1 step 3, M3)

`parse_amount_text(text: str | None, currency_hint: str | None = None) -> ParsedAmount | None`.
`ParsedAmount(minor: int, currency: str, negative: bool)`; `minor` is the magnitude (never
negative), `negative` says the text showed a minus. The Screenshot Reader copies amounts exactly
as shown; this turns them into minor units. **Anything ambiguous returns `None`** so the amount
stays blank and the user is asked (SPEC §2 rule 8). Rules, in order:

1. `None`, empty, or longer than 64 characters → `None`. Characters that only become digits by
   normalising (superscripts, subscripts, circled or bracketed digits, fractions) → `None` (`$12⁹⁹` is $12.99 on a shelf label, but normalising would make it
   1299). Otherwise text is NFKC-normalised (full-width digits, no-break spaces) and Unicode
   minus/dash characters count as `-`. Digits must be ASCII 0-9 after that. An unknown
   `currency_hint` → `None`.
2. Sign: one `-` or `+` before or after the number, or between a leading symbol and the number
   (`-$5`, `$-5`, `5.00-`, `+$20`), or accounting parentheses `($12.00)`. Two signs, or a sign
   inside parentheses, → `None`.
3. Currency: an ISO code from the minor-unit table, or a symbol from `SYMBOLS`, at the start or
   end (`USD 23.40`, `23,40 €`). A symbol with one code (`€`, `₹`, `US$`) names it; a shared one
   (`$`, `¥`, `£`, `Rs`, `kr`) needs the hint to be one of its codes. A code or one-code symbol
   that disagrees with the hint → `None`. A symbol and a code together (`$23.40 USD`) are fine
   when exactly one code fits both. No marker → the hint; no marker and no hint → `None`. Any
   other letters or symbols (`Total $5`, an unknown code) → `None`.
4. Number: digits with grouping by `,` `.` space or apostrophe, in groups of three (`1,234,567`)
   or Indian groups (`1,23,45,678`). Any other grouping, or a first group starting with 0
   (`0,123`), → `None`.
   - Both `.` and `,` present: the last one is the decimal point and appears once.
   - One separator appearing several times: grouping, no decimals.
   - One separator appearing once, followed by exactly three digits: exponent 0 → grouping;
     exponent 2 → grouping if it is `,`, `None` if it is `.` (`1.234` is a thousand in Germany
     and a typo elsewhere); exponent 3 → decimal if it is `.`, `None` if it is `,`.
   - Otherwise one separator is the decimal point. Fewer decimals than the currency has are
     padded (`$5.5` → 550). More are allowed only if the extra digits are zeros (`¥1,234.00` →
     1234, `¥1.5` → `None`).
5. More than `10^13` minor units → `None`.

Goldens: `$23.40`+USD → 2340 USD; `$23.40` with no hint → `None`; `US$23.40` → 2340 USD;
`€1.234,56` → 123456 EUR; `1 234,56 €` → 123456 EUR; `₹1,23,456.78` → 12345678 INR;
`Rs. 450`+INR → 45000; `-$5.00`, `$-5.00`, `5.00-`, `($12.00)` → negative; `(-$5)` → `None`;
`¥1,234`+JPY → 1234; `¥1.5`+JPY → `None`; `KWD 1.234` → 1234 KWD; `1,234`+USD → 123400;
`1.234`+EUR → `None`; `€23.40`+USD → `None`; `−$23.40 USD` → 2340 USD negative;
`$23.40 EUR` → `None`; `12,34.56` → `None`; `Total $5` → `None`; `$12⁹⁹`, `$12¹`, `⑴` → `None`;
`0,123`+USD → `None`.

## `money.fx`

- `convert(amount_minor: int, from_currency: str, to_currency: str, rate: Decimal) -> int`
  - `rate` = units of `to_currency` per 1 unit of `from_currency`. It must be a `Decimal`
    (anything else raises `TypeError`) and greater than 0.
  - Same currency: `rate` must equal 1; returns `amount_minor` unchanged.
  - Result = `amount_minor × rate × 10^(exp_to − exp_from)`, rounded **half-even** to an int,
    computed exactly with integers (never in a limited-precision or caller-changed decimal
    context). Both codes are checked even when they're the same.
  - Goldens: EUR 100000 at 1.0873 → USD 108730. JPY 12345 at 0.006712 → USD 8286. KWD 1234 at
    3.2541 → USD 402. USD 1 → EUR at 0.5 → 0 (half-even); USD 3 → EUR at 0.5 → 2.

## `money.splits` (SPEC §7.2)

All return one integer per member, in member order, that add up **exactly** to `total_minor`.
Invalid input raises `SplitError`.

- `split_equal(total_minor: int, members: int) -> list[int]` (`members >= 1`)
- `split_shares(total_minor: int, shares: Sequence[int]) -> list[int]` (each share `>= 1`)
- `split_percent(total_minor: int, basis_points: Sequence[int]) -> list[int]` (each `>= 0`,
  summing to exactly 10000)
- `split_exact(total_minor: int, amounts: Sequence[int]) -> list[int]` (must sum to the total)

Rule for equal/shares/percent: each member gets the floor of their exact share; the leftover units
go one at a time to the largest remainders, ties by member order (earlier member first). A negative
total is split by its absolute value and every share negated. Each share is within 1 unit of its
exact value.

Goldens: 10000 equal by 3 → [3334, 3333, 3333]. 5 equal by 3 → [2, 2, 1]. 8000 by shares
[2, 1, 1] → [4000, 2000, 2000]. JPY 100 equal by 3 → [34, 33, 33]. KWD 1000 equal by 3 →
[334, 333, 333].

## `money.simplify` (SPEC §7.2)

- `Payment(from_member: str, to_member: str, amount_minor: int)`, a frozen dataclass.
- `net_balances(debts: Iterable[tuple[str, str, int]]) -> dict[str, int]`: each
  `(debtor, creditor, amount)` gives the debtor `−amount` and the creditor `+amount`. Every member
  named appears, even at 0. Insertion order = first appearance.
- `simplify(net: Mapping[str, int]) -> list[Payment]`: nets must sum to 0 (else `ValueError`).
  Repeatedly match the biggest debtor (most negative) with the biggest creditor and pay the smaller
  of the two amounts; ties go to the member earlier in `net`'s order. Every amount is positive.
  At most `len(net) − 1` payments. Applying the payments leaves every member at 0. It does **not**
  claim to find the fewest possible payments.
- `Expense(payer: str, currency: str, total_minor: int, shares: Mapping[str, int])`;
  `Settlement(from_member: str, to_member: str, amount_minor: int, currency: str)`.
- `group_net_balances(expenses, settlements) -> dict[str, dict[str, int]]`: per **currency**
  (never netted across currencies), the payer gets `+total`, each member `−share`; a settlement
  (from pays to) gives `from +amount`, `to −amount`. Shares must sum to the total.
- Golden: A owes B 2000 and B owes C 2000 → `[Payment("A", "C", 2000)]`.
- `pairwise_debts(expenses, settlements=()) -> dict[str, list[Payment]]` (M4): who owes whom
  when Simplify debts is off. Per **currency** (upper-cased, never netted across currencies):
  1. For each expense, every member with a nonzero share who isn't the payer owes the payer that
     share. A negative share (a refund) reverses it: the payer owes that member `|share|`. The
     payer's own share creates no debt. Shares must sum to the total (else `ValueError`).
  2. A settlement (from pays to, `amount_minor > 0`, else `ValueError`) is a debt of `amount`
     from `to` back to `from`: it pays down what `from` owed `to`, and any excess means `to` now
     owes `from`.
  3. Debts between the same two members net out both ways into **at most one** `Payment`
     (debtor, creditor, positive amount). A pair that nets to 0 gives no payment.
  4. Order, separately in each currency: members are ranked by first appearance, scanning that
     currency's expenses in the order given (payer first, then the share keys in mapping order),
     then its settlements (from, then to). Payments are sorted by (debtor's rank, creditor's
     rank).
  5. A currency appears only if an expense or settlement used it, with `[]` when everyone is
     square in it.
  - Property: `net_balances((p.from_member, p.to_member, p.amount_minor) for p in result[c])`
    equals `group_net_balances(...)[c]` for every member whose net there is nonzero, and gives
    0 (or leaves out) everyone else.
  - Goldens: A paid 9000 for A, B, C at 3000 each → `{"USD": [B→A 3000, C→A 3000]}`. Add B paid
    3000 for A and B at 1500 each → `[B→A 1500, C→A 3000]`. Add a settlement C pays A 3000 →
    `[B→A 1500]`. Instead, B pays A 2000 → `[A→B 500, C→A 3000]`. A refund (A's total −3000,
    shares A −1500, B −1500) → `[A→B 1500]`. A USD and a EUR expense → two separate lists.
- `member_effect(expense, member) -> int` (M4): what one expense did to one member's balance:
  `+total_minor` if they paid it, minus their share (0 if they have none). Positive = they lent
  (are owed), negative = they owe. Golden: A paid 9000 for A, B, C at 3000 each → A `+6000`,
  B `−3000`, D `0`. A refund A paid −3000 with shares A −1500, B −1500 → A `−1500`, B `+1500`.
- `totals_by_currency(amounts: Iterable[tuple[str, int]]) -> dict[str, int]` (M4): sums per
  upper-cased currency, never across currencies; currencies in first-appearance order; a total of
  0 is kept. Golden: `[("USD", 500), ("eur", -200), ("USD", -700)]` →
  `{"USD": -200, "EUR": -200}`.

## `money.schedule`

- `parse_rule(obj: Mapping[str, Any] | None) -> RepeatRule | None` (None = one-time). Shapes:
  - `{"freq": "weekly" | "biweekly" | "monthly", "interval": n (default 1), "anchor_date": "YYYY-MM-DD"}`
  - `{"freq": "semimonthly", "days": [15, 31]}` (31 means the month's last day)
  - `{"freq": "yearly", "dates": ["01-15", "04-15"]}` (MM-DD; 02-29 → Feb 28 in other years)
  - anything else raises `ScheduleError`: the rule must be a mapping, `interval` and `days` real
    ints (not bool, float or str), `days`/`dates` non-empty lists, each date an `MM-DD` string
    that exists in a leap year (02-29 yes, 04-31 and 02-30 no).
- `occurrences(rule: RepeatRule, start: date, end: date) -> list[date]`: sorted dates in
  `[start, end]` inclusive. Monthly keeps the anchor's day, clamped to each month's last day,
  without drifting. Weekly/biweekly step 7 or 14 × interval days from the anchor, both directions.
- Goldens: monthly anchor 2027-01-31 → 2027-02-28, 2027-03-31. Yearly `["02-29"]` →
  2029-02-28 and 2028-02-29.

## `money.ledger` (SPEC §6)

- `Account(id, type, currency, statement_balance_minor: int | None = None,
  planned_payment_minor: int | None = None)`; `type` is checking, savings, cash, credit_card or loan.
- `Txn(id, account_id, amount_minor, currency, kind, occurred_at: datetime, status="posted",
  transfer_group_id=None, expense_id=None, excluded_from_spend=False)`. Signed amounts:
  negative = money out. `kind` is purchase, refund, income, transfer_in, transfer_out,
  settlement_in, settlement_out or adjustment. `status` is posted or pending.
- `Snapshot(account_id, amount_minor, currency, as_of: datetime)`.
- `balance(snapshot, txns) -> int`: snapshot plus that account's posted **and** pending
  transactions strictly after `as_of`. A currency mismatch raises `ValueError`.
  Golden: snapshot 100000 at 10:00; −2000 at 09:00 (before, excluded); −3000 at 12:00, −1500
  pending at 13:00 and +1000 refund at 14:00 (included) → 96500.
- `is_everyday_spend(txn, account) -> bool`: purchase or refund, on a checking, cash or
  **credit card** account, not `excluded_from_spend`. Transfers (including card payments),
  settlements, income and adjustments never count.
- `spend_amount(txn, my_shares: Mapping[str, int] | None = None) -> int`: positive = spending.
  A purchase of −5000 → 5000, a refund of +1000 → −1000. A purchase or refund whose
  `expense_id` is in `my_shares` counts only the user's share (SPEC §7.4): the purchase adds
  `|share|`, the refund takes `|share|` off. A partial refund is recorded as its own expense.
- `spending_total(txns, accounts: Mapping[str, Account], my_shares=None) -> int`: sum of
  `spend_amount` over everyday-spend transactions. Each counted transaction's currency must match
  its account's, and all counted transactions must share one currency; otherwise `ValueError`
  (convert first; two currencies are never added together).
- `card_bill_amount(account, current_balance_minor) -> tuple[int, bool]`: `(amount, is_estimate)`.
  The statement balance if known, else the planned payment, else what's owed on the card
  (`max(0, −current_balance_minor)`) marked as an estimate (SPEC §7.4).
- Golden: a 5000 dinner on a card, then a 5000 card payment (checking transfer_out −5000 + card
  transfer_in +5000) → spending total 5000, not 10000; checking drops by 5000.

## `money.spend_rate` (SPEC §7.4, D-009)

`spend_by_day` maps a local date to that day's net everyday spending (positive; refunds make it
lower or negative). `history_start` is the first day of the user's history.

- `daily_spend(spend_by_day, today, history_start) -> int | None`:
  `days = min(56, (today − history_start).days)`; under 14 days → `None` (ask the user; the
  forecast is labelled rough). Otherwise `ceil(max(0, net spend over [today − days, today − 1]) / days)`.
  Goldens: 123457 over 56 days → 2205. 50000 over 20 days (history_start = today − 20) → 2500.
- `cautious_daily_spend(spend_by_day, today, history_start, expected) -> int | None`:
  `N = min(8, days // 7)` blocks of 7 days counted back from yesterday (block 0 = the 7 days ending
  yesterday); under 2 blocks → `None`. Each block total is floored at 0. `p80` = the sorted totals
  at position `ceil(0.8 × N)` (1-based, nearest rank). Returns `max(expected, ceil(p80 / 7))`.
  Goldens: weeks [10000, 12000, 13000, 14000, 15000, 16000, 20000, 30000] with expected 2322 →
  2858. Weeks [0, 0, 0, 0, 0, 0, 0, 70000] with expected 1250 → 1250.

## `money.forecast` (SPEC §7.4)

- `Bill(day: int, amount_minor: int, ref: str)`: money out, `amount_minor >= 0`.
- `Income(day: int, amount_minor: int, ref: str, reliable: bool = True)`: money in. Unreliable
  income stays off the line and is returned as "possible".
- `Status` (`StrEnum`): `CLEAR = "clear"`, `TIGHT = "tight"`, `TROUBLE = "trouble"`.
- `forecast(balance, bills, incomes, daily_spend, cautious_daily_spend, buffer, days=35) -> Forecast`
  - Day 0 is today (the current balance); day 1 is tomorrow. Event days must be in `1..days`.
  - `expected[d] = expected[d−1] − daily_spend − bills on day d + reliable income on day d`
    (end-of-day balances; the order of events within a day doesn't matter). `cautious` is the same
    with `cautious_daily_spend`. Both are tuples of length `days + 1`.
  - `status`: **Trouble** if any `expected[d] < 0` (d = 0..days); else **Tight** if any
    `expected[d] < buffer` or any `cautious[d] < 0`; else **Clear**. "Below" is strictly less than.
  - `low_day`, `low_amount`: the minimum of `expected` (earliest day on ties).
  - `bill_status: dict[str, Status]`: for a bill on day `b`, the window is days `b..e`, where `e`
    is the day before the next bill or reliable income on a strictly later day, or `days` if there
    is none. Same rule over that window. Bills on the same day share a window.
  - `possible_income: tuple[Income, ...]`: the unreliable incomes.
- `what_if(balance, bills, incomes, daily_spend, cautious_daily_spend, buffer, extra_minor,
  extra_day, days=35) -> tuple[Forecast, Forecast]`: (before, after) with an extra purchase on
  `extra_day`. The purchase lowers both lines but is **not a bill**: it never shortens another
  bill's window and has no `bill_status` entry, so a bill's status can only stay or get worse.
- `amount_to_keep_buffer(f: Forecast, buffer: int) -> int`: `max(0, buffer − f.low_amount)`.
- `first_day_below(line, threshold) -> int | None`: the first day the line is strictly below the
  threshold (day 0 counts), or None. Status messages name this day ("you'd go below $0 around
  …"), not the low point, which can be weeks later.

Goldens (SPEC §10; balance 114000, buffer 10000, 35 days, no other events unless stated):

| Inputs | Expected |
|---|---|
| 2200/day, rent 90000 on day 9, pay 62000 on day 11 | expected day 9 = 4200, day 10 = 2000 (low point), day 11 = 61800, day 35 = 9000 |
| same at cautious 3000/day | cautious day 9 = −3000, day 35 = −19000 |
| status of the above | Tight; `amount_to_keep_buffer` = 8000 |
| pay on day 12 instead | expected day 11 = −200 → Trouble |
| pay 62000 is unreliable (irregular, unconfirmed) | not on the line; day 11 = −200 → Trouble; listed in `possible_income` |
| SPEC §8 board: bills 699 day 2, 90000 day 9, 3500 day 24; pay 62000 days 11 and 25; 2200/day, cautious 3000/day | Spotify Clear (window days 2–8), Rent Tight (window days 9–10: expected 3501 then 1301; cautious −3699 then −6699), Phone Clear (day 24 only: expected 29001, cautious 9801) |
| same board with buffer 30000 | Phone Tight |

## `money.plan` (SPEC §7.4 v2.2, D-013)

- `BillItem(ref, amount_minor | None, next_due_on, rule=None, paid_dates=frozenset())`;
  `IncomeItem(ref, amount_minor | None, pattern, next_on | None, rule=None, confirmed=False)`.
- `build_plan(today, bills, incomes, days=35) -> Plan(bills, incomes, overdue, unknown_amounts)`:
  - Bills: every unpaid due date from `next_due_on` through today (the stored date plus the rule's
    dates) goes on **day 1**, and the bill's ref joins `overdue`. Future dates come from the rule
    plus the stored `next_due_on`, skipping `paid_dates`, within days 1..`days`. Refs are
    `"{ref}@{date}"`, `"{ref}@overdue"` for the stored overdue date, `"{ref}@{date}@overdue"` for
    other overdue dates.
  - Income: reliable only if `pattern` is regular or fixed, or `confirmed`. Placed from tomorrow
    at the earliest (a missed payment is never assumed to arrive). With no `next_on`, it is placed
    from its rule alone; with neither, it is skipped.
  - A missing amount is never guessed: the item is left off and its ref goes in `unknown_amounts`.

## Clarifications (from the independent oracle tests, M1)

The oracle tests (`tests/money/oracle/`) were written from this contract without the code, and
they flagged these points. Each is now stated as a rule; the implementation and both test suites
agree on all of them.

- `group_net_balances`: every member named in a currency's expenses or settlements appears in that
  currency's book, even at 0; a currency appears only if something was in it.
- `simplify` returns payments in the order the greedy loop makes them.
- Monthly `interval: n` means every n months from the anchor; like weekly, monthly rules produce
  dates before the anchor too, when `start` is earlier.
- Errors not named above are `ValueError`s, raised when the function is called: same currency
  with a rate other than 1, rate <= 0, unknown currency, event day outside 1..days, a negative
  event amount, a ledger currency mismatch, expense shares that don't add up.
- `fx.convert` raises `TypeError` for any rate that isn't a `Decimal`, including `int` and `str`.
- `ScheduleError` also covers a malformed `anchor_date` and missing `days`/`dates`.
- Semimonthly day 29/30/31 clamps to a shorter month's last day; `occurrences` with
  `start > end` returns `[]`.
- `what_if`: from `extra_day` on, both lines are exactly `extra_minor` lower; before it, unchanged.
- `apply` appends the new transaction at the end of `LedgerState.transactions`.

## `money.proposals` (SPEC §2 rule 3)

- `Proposal(id: str, kind: "add_transaction", txn: Txn)`;
  `LedgerState(transactions: tuple[Txn, ...] = (), applied: frozenset[str] = frozenset())`.
- `apply(state, proposal) -> LedgerState`: adds the transaction and records `proposal.id` as
  applied. Applying an already-applied proposal returns the state unchanged. An unknown kind
  raises `ValueError`. Property: `apply(apply(s, p), p) == apply(s, p)`.
