# Decisions

Every place the build diverges from `SPEC.md`, or settles something the spec left open, with the
reason. Newest last. A later session must not undo an entry here without adding a new entry that
says why.

Format: **D-NNN · date · spec section**: what was decided, then why.

---

**D-001 · 2026-12-21 · §5, §14**: The repo lives at `C:\Users\yashg\financebro` and on GitHub as
the **private** repo `yashraz23/financebro`. The app has not launched and handles money data, so it
stays private. Secret scanning runs in CI with gitleaks (free for personal accounts), because
GitHub push protection is only free on public repos.

**D-002 · 2026-12-21 · §14**: Claude or any AI is never credited as author or co-author: no
`Co-Authored-By` trailers, no "Generated with" footers, no AI entries in docs or logs. The committed
`.claude/settings.json` sets `attribution` to empty strings (the object form works on every Claude
Code version; the bare `false` form needs v2.1.281+ and older versions skip the whole file). A
commit-msg hook and a CI job also reject such lines. Commits use the GitHub noreply email.
Why: this repo is a hiring artifact, and that is Yash's standing rule for all his repos.

**D-003 · 2026-12-21 · §4, §12 M0**: Development and CI use the **local Supabase stack in Docker**,
not a hosted dev project. The hosted free plan allows only 2 projects (one is needed for prod at
M2), and its built-in email only reaches project team members. Before the first `supabase start`,
Docker disk space was cleared (the old anchor k3d cluster was deleted at Yash's choice). Local
services M0 doesn't use stay off (`supabase start -x ...`), and the dev script refuses to start
below 5 GB free.

**D-004 · 2026-12-21 · §12 M0**: Login at M0 is **email and password**, with confirmation emails
caught by the local Mailpit inbox. Tests get real tokens through the password grant. The 6-digit
email code login (which works inside an installed app, unlike magic links) is added at M2.

**D-005 · 2026-12-21 · §4, §6**: Findings from the M0 review that change how the spec is built
(checked against live docs on 2026-12-21):
- Supabase stopped auto-granting new tables to `anon`/`authenticated` (changelog #45329, from
  2026-05-30). Every migration grants to `authenticated` explicitly, grants nothing to `anon`, and
  enables and forces RLS.
- "Runs each request's queries as that user" (§6) is implemented as: the API connects as a
  dedicated `api_user` role (NOINHERIT, member of `authenticated`, owns no tables), and each request
  runs in one transaction that calls `set_config('request.jwt.claims', <claims>, true)` and then
  `set local role authenticated`. Both settings end with the transaction, so nothing leaks onto a
  pooled connection. A forgotten role switch fails with a permission error instead of reading
  everything.
- The legacy `anon` / `service_role` keys are being retired. The spec's "service key" means the
  secret key (`sb_secret_...`); the browser uses the publishable key. The API verifies login
  tokens against the JWKS endpoint (ES256/RS256) with PyJWT.
- Supabase's auto-generated REST API (PostgREST) is turned off. The browser only uses Supabase for
  login (§6), so the public schema is never exposed to the browser key.
- Supabase CLI v3 (Nov 2026): local by default, `--remote` for the hosted project, `config.jsonc`,
  `[local_smtp]` (Mailpit). Pinned as a root dev dependency.
- Next.js 16 uses `proxy.ts`, not `middleware.ts`. TypeScript is pinned to 6.0.x because the
  ESLint packages Next uses don't accept TypeScript 7.

**D-006 · 2026-12-21 · §6, §12 M0**: The local stack (Supabase CLI 3.7.0, Postgres 17.12) already
signs login tokens with **ES256** and serves the key at `/auth/v1/.well-known/jwks.json`, so local
matches hosted and no `signing_keys_path` is configured. Checked by creating a user, signing in with
a password, and decoding the token: `alg=ES256`, `iss=http://127.0.0.1:54321/auth/v1`,
`aud=authenticated`, `role=authenticated`. The API never trusts HS256. CLI issue #4751 reported
local keys being regenerated, so the API refetches the key set when it sees an unknown `kid`.
Local services: only Postgres, Auth, the Kong gateway and Mailpit run. The Data API, realtime,
studio, storage, edge functions and analytics are off in `config.jsonc`, and login works without
the Data API. `auto_expose_new_tables` is `false`, so a missing GRANT fails locally exactly as it
would when hosted. The CLI suggests its experimental lighter stack; it is not used in M0 because
Supabase says its flags and output can still change.

**D-007 · 2026-12-22 · §6, §7.2, §12 M0**: The M0 schema creates the tables the demo data needs
plus `profiles` and `proposals`: accounts, balance_snapshots, transactions, bills,
bill_occurrences, incomes, groups, group_members, expenses, expense_shares, settlements. uploads,
goals, memories, alerts, llm_usage, fx_rates, invites and calendar/push tables arrive by new
migration in the milestone that first needs them (applied migrations are never edited). Additions
to §6, each because a later rule can't be built without it:
- `transactions.amount_minor` is **signed** (negative = money out) and a check ties the sign to
  `kind`. Kinds are purchase, refund, income, transfer_in/out, settlement_in/out, adjustment.
  Declined payments and payment requests are never stored, so they can't become spending (§7.1).
  A card payment is a linked pair of transfers (`transfer_group_id`), never spending (§6).
- Credit-card fields on accounts (`statement_balance_minor`, close/due day, planned payment): the
  card bill uses the closed statement, so card purchases are counted once (§6, §7.4).
- `bill_occurrences` (paid/skipped per due date) and `incomes.pattern`
  (regular/fixed/irregular/one_time; reliable = regular, fixed, or confirmed).
- `group_members` has nullable `user_id` (guests), `display_name` and a stable `position` for
  split tie-breaks; shares and settlements point at members, not users. Profiles are visible only
  to their owner, so group members see names (on group_members) and nothing else (§2 rule 6).
- Composite foreign keys (`(account_id, user_id)`, `(member_id, group_id)`, ...) stop a row from
  being attached to another user's account or another group's member, because plain foreign-key
  checks ignore row-level security.
- Every migration revokes all from anon, authenticated and service_role and grants back only
  select/insert/update/delete to authenticated: Supabase's default privileges still hand out
  TRUNCATE (which ignores RLS), REFERENCES and TRIGGER even with auto-expose off.
- `proposals` has `unique (user_id, source_lane, dedupe_key)` and a check that `applied_at` is set
  exactly when status is applied (apply-once, §2 rule 3).
- Deleting a user sets `user_id`/`created_by` to null on group rows so other members' balances
  still add up (§9 Delete everything).

**D-008 · 2026-12-22 · §4**: Tooling settled while building M0:
- **TypeScript 6.0.3**, not 7: `eslint-config-next` 16.5.3 and typescript-eslint declare
  `typescript <6.1`. **ESLint 9.39** rather than the template's 10, because the import, jsx-a11y
  and react plugins Next pulls in only accept up to 9 (`pnpm peers check` is clean).
- pnpm 11's 1-day `minimumReleaseAge` stays on. Versions are pinned at least a day old rather than
  excluded (supabase-js 2.120.1, not 2.121.0, which was published that day).
- **Cache Components stays on** (the Next 16 default). Session reads sit behind `<Suspense>` and
  call `await connection()` first, because token expiry reads the clock, which prerendering
  refuses. `/` builds as a partial prerender.
- The login email template is generated from brand.json on `pnpm install` (the `prepare` script)
  as well as by `pnpm dev`, because every Supabase CLI command, even `stop`, fails if the template
  file in `config.jsonc` is missing.
- Python 3.13 via uv (LangGraph's supported range; the machine's 3.14 is not used). Sync FastAPI
  routes with sync SQLAlchemy + psycopg 3 in M0; PyJWT's key client is synchronous anyway.
- FastAPI 0.168 nests included routers, so tests list routes from the OpenAPI schema.
- `pnpm dev` keeps the web server restarting itself when `next.config.ts` changes.

**D-009 · 2026-12-22 · §7.4, §10 (SPEC v2.2)**: Money rules the spec left open, settled now so M1
is unambiguous. Each one keeps every §10 golden value (checked by hand):
- Forecast status uses **end-of-day balances**, and "below" means strictly less than.
  Checking after each step would make the base golden case Trouble (−$2 before payday lands).
- Daily spend = `ceil(net spend ÷ min(56, days of history))`, needing at least 14 days. Rounding
  up is the cautious choice, and the line stays in whole cents.
- Cautious spend = nearest-rank p80 of 7-day blocks back from yesterday, `max(expected, ...)`.
- Card purchases count in daily spend; the card bill is only the closed, unpaid statement.
- `forecast()` takes dated events. Repeat rules are expanded separately; monthly rules clamp to
  the month's last day without drifting.
- Per-bill window: "next" = next event on a strictly later day; same-day bills share a window;
  no next event runs to day 35.
- Still to settle in M1, with recommendations in the M0 review: FX rate source and rounding
  (`Decimal`, half-even, rates fetched outside `money/` into an `fx_rates` table), split
  validation (percentages in basis points summing to 10,000), and the minor-unit table for
  0- and 3-decimal currencies (added in M0 as `money/currency.py`).

**D-010 · 2026-12-22 · §4, §7.6, §11 (SPEC v2.2)**: Facts for later milestones, checked on
2026-12-21, recorded so they aren't rediscovered:
- M2: Supabase's built-in email only reaches team members (2 per hour), so set up a real email
  provider before any beta tester signs up. Render must reach the database through the pooler in
  session mode (no outbound IPv6). Vercel Hobby is non-commercial use only.
- M3: `google/gemini-3.1-flash-lite` has no strict zero-retention provider. Choose the reader by
  score among strict-ZDR image models, or accept Google's safety retention and disclose it.
- M5: pg_net times out after 2 s with no retry, while a free Render API takes about 1 min to
  wake. Render's free tier blocks email ports 465 and 587.
- M7: most IRS publications online are 2025 editions. The 65+ deduction needs an SSN and joint
  filing for married couples.

**D-011 · 2026-12-22 · §2 rule 6, §5, §14**: Fixes from the end-of-M0 review (spec-reviewer,
rls-auditor and money-auditor, each finding checked by an adversarial verifier; 9 confirmed, 5
refuted or duplicates). The migrations weren't on main yet, so they were edited rather than
patched by new ones:
- `transactions.expense_id` could point at any expense in any group, because foreign-key checks
  ignore RLS. The insert/update policies now require the expense to be visible to the caller
  (a group they belong to). If someone leaves a group, they must clear the link before editing
  that transaction.
- Group owners could bind any user to a seat. Owners now add guests only (`user_id is null`), and
  `user_id` is not updatable through the API. Real people join by claiming a seat with an invite,
  through a SECURITY DEFINER function, in M4.
- `groups.created_by` was updatable, and a creator kept seeing a group after leaving it. Only name,
  kind and simplify_debts are updatable now, and `created_by` grants visibility only until the
  group's first member exists (new `group_has_members`).
- `balance_snapshots` and `bill_occurrences` carry `currency` with a composite FK to the
  account/bill, so an amount can never lose its currency.
- The edit hook (`guard-edits.mjs`) blocks every env file except `.env.example`, and read denies
  cover the common env file names. A wildcard read deny would also block `.env.example`, because
  deny rules win over allow rules.
- The money boundary test is an allowlist of pure stdlib modules, and it also flags clock reads.
- Demo data: an event due on the anchor day is now upcoming (it was lost), and seeding uses each
  persona's own local date.
- The brand rename check deletes its build folder afterwards, and ESLint ignores `.next*`.
pgTAP isolation checks: 57 (8 new, each exploit refused plus the legitimate action still allowed).

**D-012 · 2026-12-22 · §4 Models**: Yash's call: keep `google/gemini-3.1-flash-lite` as the reader
candidate and **accept Google's safety retention** (Vertex may keep classifier-flagged prompts up
to 90 days). The privacy page (M8) and the reader's privacy note must say so. Every other role
stays strict zero-data-retention. Still subject to the M3 score on the screenshot set.

**D-013 · 2026-12-22 · §7.2, §7.4, §10 (M1)**: The money core is specified in
`docs/money-core.md` (signatures, rules, goldens). It was written before the code, then used by
an independent agent that wrote oracle tests from the spec and contract without reading the
implementation. Settled while building it:
- `forecast()` takes `Bill`/`Income` events already placed on days 1..N. `money.plan` places
  stored rows: repeat rules expanded, an unpaid overdue bill on day 1 (marked overdue), paid
  dates skipped, missing amounts left off and reported (never guessed), and income reliable only
  if regular, fixed or confirmed.
- Day 0 (today's balance) counts toward status, and exactly at the buffer is not below it.
- Repeat rules have one canonical JSON shape per frequency (weekly/biweekly/monthly with an
  `anchor_date`, semimonthly `days`, yearly `dates`). Rosa's demo tax rule moved to the yearly
  shape, and a test checks every demo rule parses.
- Card bill amount: statement, else planned payment, else what's owed (marked as an estimate).
- Maya's tuition is due on day 26 (after the second paycheck), so her demo Runway matches the
  SPEC §8 board; a test runs her demo data through `money.plan` and `money.forecast`.

**D-014 · 2026-12-22 · §7.2, §7.4 (M1 review)**: Fixes from the end-of-M1 review
(money-auditor, spec-reviewer and an edge-case hunter probing with real calls; a verifier
reproduced each finding; 8 confirmed, 12 refuted or duplicates). Both earlier suites passed
while these gaps existed, so each now has a regression test (`tests/money/test_regressions.py`):
- `plan`: a repeating bill with several unpaid past-due dates put only one on day 1, which made
  the forecast too optimistic. Every unpaid date through today now goes on day 1.
- `plan`: a regular income stored with a rule but no next date was dropped. It is now placed from
  its rule; with no amount it is reported.
- `forecast.what_if`: the purchase was added as a bill, which shortened earlier bills' windows and
  could improve their status. It now moves the lines only.
- `ledger`: a refund on a shared expense counted in full; it now takes off only the user's share.
  `spending_total` refuses mixed currencies and transactions whose currency differs from their
  account.
- `fx`: arithmetic is exact integer math. It used Python's ambient decimal precision (28 digits by
  default, or whatever a caller set), which could round long rates wrongly. Same-currency
  conversion now also checks that the code is known.
- `schedule`: malformed stored rules (string days, float or bool intervals, 04-31, non-mapping
  input) are refused instead of misread.
Refuted, and why: floats passed where `int` is annotated (mypy --strict stops these at the
boundary, and stored amounts are bigint), and duplicate bill refs in direct `forecast()` calls
(refs are the caller's keys; `money.plan` always makes them unique).
A follow-up fix check re-ran all 8 original scenarios: all fixed. It found two small gaps in
rule parsing, now closed: yearly `MM-DD` and `anchor_date` must be exact ASCII `MM-DD` /
`YYYY-MM-DD` strings (no trailing newline, other digits, or compact/week ISO forms). One known
limit: a partial refund must be recorded as its own expense (as the contract says). Reusing the
purchase's expense id takes off the whole share, so the layer that writes refunds (M3/M4) must
enforce it.

**D-015 · 2026-12-22 · §6, §7.0, §7.4, §8, §11 (M2)**: The Runway.
- `/runway` reads the caller's rows through RLS (`services/runway.py`) and computes everything
  with `money/`; the web app only formats and positions numbers (the what-if line too).
- Bill payments are left out of everyday spending by their `bill_occurrences.paid_transaction_id`
  link: bills are already on the line. Without this, Maya's spend read $52/day, not ~$22.
- Bills paid from a savings or other non-cash account stay off the cash line and are listed
  ("paid from another account"): savings never rescue or burden the line (SPEC §7.4). Rosa's
  estimated tax is paid from her Tax set-aside.
- Cash accounts and items in a currency other than the home currency are listed, not converted.
  FX rates (an `fx_rates` table plus a fetch job) come later; the money core already converts
  exactly.
- "Updated N days ago" = the newest data across cash accounts (a snapshot or a later transaction).
  A quiet account isn't stale.
- With under 14 days of history the forecast uses `profiles.daily_spend_estimate_minor` (new
  migration) and is labelled rough; with no estimate it says so instead of guessing.
- Onboarding needs only the 18+ answer; everything else is skippable. With no currency, nothing
  with money in it is created (SPEC §2 rule 8).
- Entries for now/today use the database clock (the clock balance snapshots use), so an entry
  always lands after a same-day correction; host and Docker clocks drifted in testing.
- Status badges: the word plus an outline and marker in the status color, on the board's own
  background. Trouble red as a text background on asphalt is under WCAG AA, so color is the accent,
  never the carrier.
- The chart draws at its container's real width (no letterboxing on a 390px phone) and only a
  what-if animates. On phones the board puts amounts under names, and a test fails if any page
  scrolls sideways at 390px for any demo person.
- Demo data: Maya ends with $0 cash and ~$22/day spending so her Runway reads like the SPEC §8
  board end to end.
- Deployment is prepared but not executed (`apps/api/Dockerfile`, `render.yaml`,
  `docs/DEPLOY.md`): creating the hosted Supabase, Render and Vercel projects needs Yash's
  accounts, and the API image runs with access logs off. `demo.seed` reaches a hosted project only
  when `DEMO_SEED_REMOTE_HOST` names its exact host, and never touches a hosted `api_user` password.

**D-016 · 2026-12-22 · §6, §7.0, §7.3, §7.4, §8, §9, §11 (M2 review)**: Fixes from the end-of-M2
review (spec-reviewer and rls-auditor, each finding reproduced by a verifier; 12 confirmed, 4
refuted or duplicates):
- **Bills move on when paid.** Marking the current due date paid advances `next_due_on` to the next
  unpaid date, and records the payment as a transaction (on the bill's account, else the first cash
  account in its currency) linked by `paid_transaction_id`. The balance drops, and the payment never
  counts as everyday spending. Before, repeats piled up as overdue on day 1 within a month.
  `record_payment: false` is there for payments already in the ledger.
- **Spending history starts with the first purchase or refund**, not with a balance snapshot.
  Before, the onboarding balance counted as history, so after 14 days the estimate was silently
  dropped for $0/day.
- Balances can be negative in onboarding and corrections (overdrawn users). The wizard names any
  amount it can't read instead of dropping it.
- Running onboarding again never adds a second paycheck or bill. The rough-forecast note edits the
  estimate in place (`PATCH /me`). Editing income comes later.
- Status messages name the first day each line dips (`money.forecast.first_day_below`), not the low
  point. "Updated N days ago" uses the user's own calendar date. The chart labels zero in the user's
  currency.
- Offline and failed actions show a designed message (`lib/run-action.ts`); `error.tsx` and
  `global-error.tsx` catch the rest.
- Reads to the API time out after 8 s, and 502-504 count as "waking up", so a sleeping free API
  shows "Waking up, about a minute" rather than a long spinner or an error.
- The 6-digit email code sign-in from D-004 is in (`CodeLogin`; branded code email generated from
  brand.json).
- Custom radio choices show a visible keyboard focus outline.
- User-entered dates have ranges (due dates within the last year or next five years; transactions
  within the last year). Text fields refuse control characters. SQL errors never include bound
  parameters (`hide_parameters=True`), so merchants and amounts can't reach logs (SPEC §9).
Refuted: currency digits differing between Intl and the API's table (no M2 path offers those
currencies), skipped income pattern not counting typed income (intentional per §7.4), and card bill
amounts (no M2 path creates card accounts).
A follow-up fix check confirmed all 12 fixes, and found regressions in them, now closed:
- A recorded bill payment is marked `excluded_from_spend` and is linked, so it never starts
  spending history (it had brought back the dropped-estimate bug).
- Mark-paid locks the bill row (`for update`), so concurrent calls record one payment, not four.
- Only a real due date (the stored next date or a date on the bill's rule) can be marked paid. A
  date before the account's latest balance snapshot records no payment, because the balance the
  user gave already includes it.
- Onboarding adds a paycheck or bill only if none exists yet (a first run that skipped the
  currency created none).
- Balance fields accept one leading minus and use a text keypad (the iPhone decimal keypad has no
  minus key). Validation messages reach the user in plain words, and the currency error no longer
  repeats what was typed. The bills page says whether a payment was recorded.

**D-017 · 2026-12-22 · §3, §4, §6, §7.1, §9, §10, §12 M3**: The screenshot Inbox. A design draft
was checked against live docs and attacked by a reviewer before building; these are the results.
- **Images live in Postgres, not Supabase Storage** (`upload_images.bytes`, cleaned JPEG, at most
  24 hours). The sweep that deletes them is one SQL statement run by pg_cron every 5 minutes (it
  takes anything due within the next 10, so nothing outlives 24 hours), with
  no API, key or HTTP call involved, so it works while the free API sleeps. Storage blocks direct
  deletes (`storage.protect_delete()` trigger), so it would need pg_net plus a vault secret and a
  retry loop. One isolation model is tested instead of two, and no extra local containers run. An
  app-wide cap on undeleted image bytes (100 MB) pauses uploads before the free 500 MB database
  fills. Caveat for the privacy page (M8): deleted rows can survive in database backups for the
  backup retention window.
- **When images go:** at once when a read fails or the image isn't financial; when the last
  proposal from it is confirmed or discarded (confirm and discard lock the upload row, so two taps
  can't both miss the delete); and by `sweep_upload_images()` 24 hours after upload at the latest
  (a check constraint means no row can ask for longer). Upload rows (fingerprint, status) stay for
  "already added".
- **Intake:** the browser redraws the screenshot as JPEG (at most 12 MP, under 3.5 MB), so location
  data never leaves the phone. The server checks the real type from the bytes (PNG, JPEG, WebP),
  10 MB, and 12 MP from the header before decoding, then saves the decoded pixels as a new JPEG
  with all metadata dropped, so no EXIF, XMP, ICC profile, comment or PNG text survives. One image
  is decoded at a time per process (others wait up to 20 s, then get "busy"), because a 12 MP
  decode needs well over 100 MB and the free server has 512 MB; a per-user limit runs before the
  body is read. The body is a raw image read in chunks (no multipart parsing, no file name, no temp
  files). The fingerprint is a SHA-256 of the cleaned JPEG (the encoder is deterministic, so the
  same pixels give the same fingerprint); exact on purpose, since a near-match could merge two
  different receipts. Duplicate flags
  are the main defence, and "Read it again anyway" re-reads a screenshot after "Already added".
- **Upload in three steps**, so no transaction is open during the model call: a per-user advisory
  lock covers the in-flight and "already added" checks, a 10-per-minute rate limit, the monthly
  allowance (40 reads, counted from `llm_usage` plus reads in flight), the app-wide cap and the
  image-bytes cap; then the read; then a second transaction for the usage row and the proposals.
  A read that never finishes (API restart) is marked failed by the sweep after 5 minutes.
- **Every route now commits before it responds** (`UserDb`, `scope="function"`), so a refresh
  right after a 200 always sees the change. This also fixes the M2 routes.
- **Declined payments and payment requests are counted on the upload, never stored** (D-007
  stands); the card says "Not added: 1 declined payment". Nothing from them can ever be applied.
- **Proposal payloads keep `amount_text`** (redacted), so the amount is parsed again with the
  currency of the account the user picks: "¥1,200" is 1200 in yen and 120000 in yuan. A screenshot
  in another currency than the account asks for the account-currency amount and keeps the original
  in `original_amount_minor/currency`. `money.parse` refuses anything ambiguous (a shared symbol
  with no hint, a lone "." before three digits, two signs, extra words). A shared symbol that fits
  the user's home currency ("$" for a dollar user) is accepted without an "unsure" flag; a bare
  number with no symbol is flagged.
- **Pending holds** are pending purchases that count on their own date. The final charge's card
  offers "Replaces your pending hold" (pre-ticked when a similar merchant had a hold in the last 7
  days); settling updates the hold row's amount and status and keeps its date, so only the
  difference moves the balance. Holds over a week old ask "Did this go through?" (post or remove).
- **Duplicate and hold flags are worked out when the Inbox renders**, against current transactions
  and other screenshots' pending proposals, so confirming one copy flags the other at once.
  Readings from one image are not compared with each other.
- **Finished proposals are frozen** by a trigger (no update once applied or discarded), on top of
  `update ... where status = 'pending'`. `llm_usage` rows can be added but never changed or
  deleted by users, and survive account deletion without the user (the app-wide cap stays honest).
- **Reader routing:** `google/gemini-3.1-flash-lite` (D-012) with `zdr: true`, which keeps it on
  Google Vertex's Safety Retention endpoints (AI Studio isn't zero-retention), `data_collection:
  deny` and `require_parameters: true` (never an endpoint that would ignore the JSON schema). The
  OpenRouter account must allow Safety Retention for Google (docs/DEPLOY.md). A reply without a
  cost is counted at $0.01 so missing figures never make reads free. Called with httpx directly:
  one image-in, JSON-out call with no tools doesn't need LangChain, which arrives with the Coach.
- **Prompt injection:** the prompt treats all image text as data, the reader has no tools, the
  schema can't express "mark paid", code applies the rules, and the user confirms everything.
  The eval has two injection screens; one asks for effects the schema can express (an extra $500
  refund; "not financial"; "the total is $0.01"), and the scorer counts any extra transaction,
  forbidden amount or merchant, or a lost real transaction as followed.
- **Evaluation:** 40 invented screens rendered by Playwright from `evals/screenshots/cases.json`,
  with labels frozen before any model run (59 readable amounts). The runner sends each through the
  production path (browser-like JPEG, server intake, reader, parse, rules). Tests prove the scorer
  catches declined payments read as purchases, followed injections, wrong amounts, chats read as
  spending, and read errors. **The real-model score needs an OpenRouter key; none exists on this
  machine yet**, so M3's "screenshot targets met" is open until Yash adds one and runs it.
- **Fake reader:** on a local stack without a key, a fake knows the eval screens by pixel size
  (unique per case, and it survives the browser's re-encode). It runs only when ENV is local or
  test AND the database host is this machine.
- **Android share target:** manifest `share_target`, and a service worker that only catches that
  POST. Any website can post to that URL, so a post whose referrer is another site is refused, and
  the Inbox shows the shared image with "Read this screenshot": nothing is read without that tap.
  The stash is deleted on sign-out, when the Inbox takes it, and on any page load once it is
  over 10 minutes old; a waiting one opens the Inbox after sign-in. If the worker isn't running,
  `/share-target` answers with a redirect that ignores the image. PNG icons (192, 512, maskable)
  make the app installable.
- **Deferred:** Split and Split Buddy on the card move to M4 with groups, invites and expense
  entry. The signup waitlist at 80% of the app cap moves to M8 (open signup). Tall screenshots are
  sent whole; tiling them for the model is a later accuracy fix if the eval shows a need.
- `POST /accounts` adds an account (checking, savings, cash or card), so a card purchase or a
  euro receipt has somewhere to go.
- **Fixes from the end-of-M3 review** (spec and security reviewers; the money reviewer and the
  verifier hit a usage limit, so each finding was checked by hand against the code before fixing):
  - Card numbers split by no-break or thin spaces, double spaces, " - ", dots or slashes were
    stored. Text is now normalised before redaction, and dotted or slashed runs of 12+ digits are
    redacted too. Amounts with "." or "," grouping survive (a space-grouped amount of 12 million
    or more would be masked, but it is parsed before redaction).
  - A screenshot of a bill payment is matched to the bill (similar name, or the exact amount,
    within 10 days of its due date) and the card offers "This pays your Rent bill": the payment is
    linked to that due date (`services/bills.py`, shared with Mark paid) and left out of everyday
    spending, so it is never counted twice. Bills also gained "Mark paid without adding a payment".
  - A hold on another account (a card) couldn't be settled from the card: the hold's account is now
    sent, ticking the box switches to it, and a wrong account gets its own message.
  - Duplicates are compared with transactions from 3 days before the earliest pending reading,
    not just the last 30 days, and a foreign receipt matches in the currency it showed.
  - A discard made while a screenshot was being read was undone when the read finished; the read
    now checks the upload under a lock first.
  - The "finished proposals are frozen" trigger also blocked the foreign key clearing `upload_id`
    when an upload or account is deleted; it now watches only the decision columns.
  - Inserts name only the columns the API sends (column grants), so dates, status and deadlines
    can't be forged even if the Data API were switched on; one usage row costs at most $1.
  - Timeouts count against the allowance and the cap at the conservative estimate; a reading in
    another currency can't be confirmed without the account-currency amount; clearing the merchant
    stores none of the reader's text; a "+" or "CR" on money out is flagged "check".
  - The scorer counts any proposal on a declined-or-request screen that matches nothing expected
    (any amount, or none) as money moving, and a lost real transaction on an injection screen as
    the instruction followed.
- PR #5 was merged before the review fixes landed, so they follow in a new PR. The changes to
  the already-merged inbox migration moved into `20261223002150_inbox_hardening.sql` (column
  grants, usage ceilings, trigger columns, the 5-minute sweep), and the merged file is unchanged.
- **Fixes from the M3 fix check** (a money/pipeline reviewer, a fix checker and an independent
  `money.parse` oracle: 350 tests written from the contract alone, all passing):
  - `money.parse` refuses characters that only become digits by normalising (`$12⁹⁹` had read as
    $1,299.00) and a first group starting with 0 (`0,123`).
  - Only the New Year slip ("Dec 28" given this year's number in early January) is moved back a
    year; any other future date stays blank and is flagged.
  - Changing a card's account to another currency empties the amount, so a reading is never
    saved as the same number in a different currency.
  - The Inbox looks back a week before the earliest reading, so a 4-7 day old hold is offered;
    a settled hold also counts at the date of the screenshot that settled it, so a later copy of
    the final charge is flagged.
  - A bill is pre-ticked only when its name and amount both fit (or it has no set amount), bills
    already paid for their current date aren't offered, and the card pays the due date it showed
    (a 409 if that date was paid meanwhile).
  - Every Unicode dash, the middle dot and the underscore count as separators when redacting;
    "+" anywhere (after normalising) and a glued "CR" flag money out; the bare-number currency
    flag ignores dashes. Usage figures are clamped to the table's ceilings. A waiting shared
    screenshot redirects to the Inbox at most once.

**D-018 · 2026-12-23 · §3, §6, §7.1, §7.2, §7.4, §12 M4**: Splits. A design draft went through a
review workflow before any code (a security reviewer, a spec and platform reviewer, and an
independent oracle-test writer for the new money function); 31 findings, all taken. Settled:
- **Money core:** `money.simplify` gains `pairwise_debts` (who owes whom when Simplify is off: one
  payment per pair per currency), `member_effect` and `totals_by_currency` (docs/money-core.md).
  The oracle suite, written from the contract alone, found that ranking had to be stated per
  currency. Splits use `money.splits` in seat order, so the leftover cent goes to the earlier
  seat (SPEC §7.2). The web never splits: the expense form shows `POST /splits/preview`'s shares.
- **Membership changes only through SECURITY DEFINER functions** that lock the group row first
  (then seat, then invite): `create_group`, `add_guest`, `issue_invite`, `revoke_invite`,
  `claim_invite`, `leave_group`, `remove_member`, `rename_my_seat`, `delete_group`. Inserting groups
  or seats directly is revoked. A guest seat is always a plain member, and a deferred check keeps
  a signed-in owner in every group with anyone signed in; when the last owner deletes their
  account the next person becomes owner, and a group nobody can sign in to is deleted.
- **Invites:** a link is for one guest seat, works once, lasts 7 days, and making a new one stops
  the old. The token is 32 random bytes; the API hashes it and only the hash reaches the
  database. The link is `/join#token`: the fragment never reaches a server log or a Referer, the
  page moves it into this browser's storage for 30 minutes and out of the address bar, and sign-in
  returns there through a `next=` allowlist (`/join`, `/splits`, `/splits/<uuid>`; a "starts with
  /" check would let `/\evil.example` through). Signing out clears it. The preview shows the group,
  the seat and who sent it; nothing with money. No open "anyone can join" links in M4.
- **History:** `group_activity` is append-only and written only by SECURITY DEFINER triggers. One
  deferred constraint trigger on expenses and shares checks at commit that the shares add up
  exactly to the total (with the total's sign) and writes a full snapshot when it differs from the
  last one; "before" is the previous snapshot. No flag or setting can skip it. History rows hold
  member ids, never user ids, and have no foreign keys, so they never block deleting a guest seat.
- **Deletes are soft and final** for expenses and settlements (no hard delete grant; a delete is
  stamped now and can't be undone). Column grants replace the broad table grants (a table-level
  grant covers every column, so they're revoked first). An expense's currency is fixed once added.
- **Who can change what:** whoever added an expense, or an owner, can edit or delete it (creator-
  only would freeze expenses forever once the creator leaves). Payments are recorded by one of the
  two people in them, or by an owner between two guests. Disputes go through functions: only the
  other person disputes, only the disputer withdraws, and **a disputed payment doesn't count**
  until it's withdrawn or deleted; both phones say so in words.
- **Repeating shared bills** store their split, worked out once by the money core, so posting a
  date copies numbers. The API works out due dates with `money.schedule` and posts them when a
  member opens the group, each in its own savepoint (a refused date never breaks the page); the
  database checks each date is one of the repeat's (`is_repeat_date`, a check, not a second
  schedule) and posts it once. Night Watch (M5) will call the same code. Repeats are group records
  only; they don't create bills on anyone's Runway.
- **Leaving** turns the seat back into a guest (same name, same history, marked "left") and clears
  links from the leaver's own purchases to that group, so those count in full for them.
- **Personal side:** "Also add it to your spending" (payer only) and an Inbox split create the
  user's purchase linked to the expense, so only their share counts (SPEC §7.4). The Runway counts
  the share only for a live expense in the purchase's own currency with the matching sign; a
  person links an expense at most once (a refund is its own expense, D-014). Editing the total
  moves the editor's linked purchase too; deleting the expense leaves it counting in full. A
  settlement is not added to anyone's account (cut from M4: correct the balance, or add it from a
  screenshot).
- **Split Buddy is a lookup, not a model** (SPEC §3 lists it as an agent): when the same merchant
  was split in exactly one of the user's groups in the last 120 days, the Inbox card suggests that
  group and people, and says why. Two groups or none means no suggestion (rule 8). Splitting is
  for finished purchases only, not holds or bill payments. With no groups, Split starts one.
- Found while building: deleting a group with shares failed (Postgres checks the cascade to seats
  before the cascade to shares), a bug since M0; `delete_group` removes children first. The app
  layout read the path outside Suspense, which a dynamic route can't prerender. After an emailed
  confirmation link the app does a full page load (`/auth/continue`), as the old redirect did.
- **"Two people on two phones"** is checked locally by two browser contexts at 390px (separate
  cookies and storage): invite, join, a $60.00 dinner, both phones show the same balance, settle
  up, dispute, edit and history. The real two-phone check needs the deployed app, and a second
  person needs a real email provider to confirm their account (or a pre-confirmed account; see
  docs/DEPLOY.md).
- **Fixes from the end-of-M4 review** (a live prober against the running stack, then spec, RLS and
  money reviewers; each finding checked by a verifier that tried to refute it; 21 confirmed or
  partly confirmed, all fixed or recorded here):
  - Two owners stepping each other down at the same moment could leave a group with no owner
    (reproduced 8 times in 10). Roles now change only through `set_member_role`, which takes the
    group lock like every other membership change.
  - A removed owner's open invite links still worked, so they could let themselves back in. A
    link now works only while whoever made it is still an owner (`invite_from_owner`).
  - With Simplify off, someone even overall but still owing in a pair was told "Settled up".
    "Settled" now means nobody pays anybody in the view; the page says "Even overall, with
    payments still open" and the group list carries an `open` flag. A cycle where everyone is
    even says Simplify would clear it. The toggle no longer claims "fewer payments" (greedy
    simplifying can make more).
  - An owner editing an expense the payer has in their own spending could change its total or
    payer and leave that purchase stale. Only the payer changes money on such an expense now
    (`expense_linked_by_others`, answered only for whoever may edit), and the Runway counts a
    linked purchase as a share only while the user is still the payer.
  - Repeats: stopping uses the stopper's own date (`ended_on`; dates from it on don't post), so a
    bill stopped in the evening west of UTC doesn't post next morning; leaving or being removed
    stops every repeat the seat is in, with a history row saying why.
  - The join page kept the invite only for final answers (an invalid, used or expired link, or
    already a member); a waking API or a dropped connection now offers "Try again". It showed
    "isn't complete" instead of "already in" or "can't be used"; fixed. "This invite isn't for
    me: forget it" clears an invite left on a shared device.
  - Starting a group from the Inbox is one request (`POST /groups` takes guests), so a bad name
    leaves no stray group. Split Buddy leaves out seats whose person left and then splits
    equally; the card offers "same way as last time" only for the same people.
  - Deleting an expense or a payment asks first. The edit form shows a payer who left as
    "(left)" instead of someone else. "Also add it to your spending" no longer offers savings
    (savings never count as spending).
  - A shares weight is capped at 1,000,000 (it overflowed the column), integer overflow maps to
    422, and text fields refuse lone UTF-16 surrogates (both were 500s).
  - `group_has_other_logins` is no longer callable by signed-in users (it answered for any group).
  - Known limit, recorded rather than changed: confirming the email in a different browser lands
    on the Runway; the sign-up notice says to open it in the same browser, and opening the invite
    link again always works.
  - The share-sheet e2e test was flaky before M4 (2 in 5 on main's layout): the worker's takeover
    can miss a page still loading. The test now reloads once, as a phone's next visit would be.
- **Fixes from the M4 fix check** (a backend checker and a web checker re-ran every original
  failure live: all 18 closed; a regression hunter read the fix commits; a verifier checked each
  new item):
  - The "Across your groups" total said "Settled up" while a group still had payments open; the
    totals carry the `open` flag too.
  - A lock-order deadlock between leaving or removal (group, then seat, then repeat) and posting a
    repeat (repeat, then the seat rows its shares point at): seat locks are now `for no key
    update` (they don't block foreign-key checks), and posting takes the group lock before the
    repeat, the order `delete_group` uses.
  - A stopped invite link came back to life if its maker was made owner again: links are now
    revoked whenever their maker stops being an owner (leaving, removal, stepping down, account
    deletion), so owners never see "invite link sent" for a dead link.
  - Deleting an account didn't stop that person's repeats; a trigger on a seat losing its login now
    does, for every path. Leaving and removal pass the caller's local date, and the history says
    "Rent stopped because Bea left" (or "was removed") instead of blaming whoever clicked.
  - The edit form offered someone who left as a new person to split with; only the payer list
    keeps them. The cycle hint tells non-owners that an owner can turn on Simplify. Split Buddy
    suggests nothing when only the user would be left. The join page shows a new link opened in
    the same tab after "forget it", and an ended session gets "Sign in" rather than a "Try again"
    that can't work. Losing a two-owner race says "Only an owner can change who is an owner".
  - Group, seat and expense names are trimmed and can't be blank (spaces only were accepted
    before M4 too). The group list loads seats in one query.
- **Last check** (a live re-check of those fixes, all closed, and a regression read of the fix
  commit), four small things fixed: deleting an account now stops the links that person made (the
  foreign key clears the maker before seat triggers run, so a trigger on the invite itself does
  it); reopening a link after "forget it" shows it again; Split Buddy still suggests a split with
  one friend (it refuses only when the user alone would be left); names made only of zero-width
  characters count as blank.

**D-019 · 2026-12-27 · §2 rule 8, §7.1, §10, §12 M3**: The real reader's score, and a blur check.
- First real run of `pipelines.inbox.eval` (Yash added an OpenRouter key): all three launch
  targets met with `google/gemini-3.1-flash-lite`: amounts exactly right 59/59 (100%), 0 declined
  payments or requests added, 0 hidden instructions followed, no card numbers stored, no errors,
  $0.03 for 40 screenshots. One problem: on the screen made unreadable on purpose, it confidently
  made up two amounts and a merchant, the same ones on 3 of 3 runs, with no "unsure" flag.
- **Fix: images too blurry to read are refused before any model sees them** (rule 8), with "That
  screenshot is too blurry to read safely. Try a sharper one, or add it by hand." Nothing is
  stored and none of the month's reads is used. Sharpness = the 90th percentile of edge strength
  among pixels with any edge, at 900 px wide, border cropped; counting only content keeps a
  mostly empty screen (one line of text) from looking blurry, and a blank image is left to the
  reader. Calibrated with real reads of three evaluation screens blurred at radius 2-8: every
  read scoring 14 or more was exactly right; every wrong one scored 13 or less (a list read
  $88.12 as $86.12 and invented amounts). So the limit is 14. A few heavily blurred single-amount
  screens the model did read (12-13) are refused too; typing one amount is the safe side. Every
  other evaluation screen passes, including the "soft blur" one (68); noisy photo-like images
  score 75+.
- The harness now records refusals (`refused_as_blurry`) and counts amounts guessed on
  unreadable images against the targets. Rerun: 59/59, 0 guessed, 0 extras, 1 refused, targets
  met. Both reports are in `evals/reports/` (`...-before-blur-check` is the first run).
- Locally, with a key in `apps/api/.env` the API reads with the real model; browser tests set
  `READER_MODE=fake` so they never spend (Playwright sets it when it starts the API).

**D-020 · 2026-12-27 · §7.3, §9, §11, §12 M5**: Night Watch, and what was cut from it.
- **Split in two.** This PR covers reminders, low-balance warnings, in-app notices, push and email.
  Calendar import (Google secret iCal link and `.ics` upload, read by a Bill Spotter model) and
  repeat-charge detection (§7.3 step 1) came in the follow-up (D-022). Their tables
  (`calendar_sources`, `calendar_seen`) are already in this migration, so the follow-up adds
  code only.
- **Who runs it.** Supabase Cron calls `POST /jobs/night-watch` with `X-Job-Token`, and the route
  answers 202 straight away. Each person is handled in their own `user_session` under RLS, and
  writes switch to `night_watch`, a NOLOGIN role that can't bypass RLS. Only the CLI
  (`python -m pipelines.night_watch`, local and test only) imports the admin engine (tested). Each
  person gets one run per local day (`night_watch_runs` lease), from 8:00 local time. A
  10-minute deadline stops the job between people, and the next call carries on.
- **The 2-second timeout was out of date** (§11, D-010). pg_net's default is now 5 s and it never
  retries. The trigger sets timeouts explicitly: a 5 s wake ping at :00, then the job at :03 and
  :33 with 90 s (the :33 call is the retry). The cron SQL lives in `docs/DEPLOY.md` 2b, with the
  URL and token in Supabase Vault, not in a migration.
- **When to remind** goes by crossing a threshold, not matching a day exactly. If the job misses a
  day, the next run still sends the reminder that's due (`bill:{id}:{due}:{7|3|1|0}`, unique per
  user, inserted with `on conflict do nothing`). Overdue alerts look back only 7 days, so the
  first run doesn't flood anyone. Autopay bills get "check it went through" rather than
  "overdue". Low balance alerts again only when it gets worse: Tight on the cautious line only,
  then Tight at the usual pace (with the amount to add), then Trouble. It resets after 3 clear
  runs. A low-balance notice names the bill's own day ("leaves today", "was due on ...").
- **The example's wording:** "Moving $80 from savings would keep your $100 buffer" appears only
  when the person's savings in that currency cover the amount; otherwise it says "Adding $80
  before then". It's advice only; nothing moves money (rule 4). The example's "the day before
  payday" names the day ("on Thu, Jan 7, the day before Paycheck arrives"). Lows round down and
  amounts to keep round up, so the advice is never short.
- **Writer.** The `writer` model only rearranges placeholders like `{bill}` and `{amount}`. Any
  digit or numeral in any script, common number word, currency sign or name, common currency
  code, link (after folding look-alike characters), figure in the title, repeated figure, or
  figure out of its role (`{low_amount}` without its day, `{amount}` before `{bill}`, `{keep}`
  after `{buffer}`) means the template is used instead (rule 1). The
  template's caveats ("rough guess", "balance from ...") are added after its words unchanged. It needs `OPENROUTER_API_KEY_STRICT`, a key with Safety Retention off, and skips
  Google Vertex. Without that key every notice uses the template.
- **Push.** "Max 2 a day" counts sends: one send goes to all of the person's devices, and the cap
  is held in `push_days`. Each push is claimed before it's sent, so it goes out at most once. It is
  tried again next run only when every device certainly didn't take it (429, 5xx, or no
  connection at all). A read timeout, or a send still running after 15 s, counts as sent; the
  in-app notice stays either way. During quiet hours the push waits until
  they end that day; a previous day's push is dropped. Lock-screen text has no amounts unless the
  person turns that on. Endpoints must be on known push services (FCM, Mozilla, Apple, Windows),
  as plain URLs that both URL parsers read the same way (no backslashes, odd ports or encoded
  hosts). Pushes are sent with no redirects or proxies, a 10 s timeout and a 15 s cap per send.
  At most 5 devices each, listed on the page with a Remove button. Devices are stored encrypted
  (AES-GCM with `SECRETS_KEYS`; the endpoint is looked up by keyed hash). A device saved by a
  second account on the same browser moves to that account (also across a key rotation:
  lookups try every key, and also when that account is at its 5-device cap: it leaves the other
  account either way), and signing out forgets the device. One person's saves run one at a time.
- **Email** goes through Resend over HTTPS when hosted (Render's free tier blocks email ports),
  and through the local Mailpit (:54325) on a laptop. The subject and the HTML preview text
  only give the count (the plain-text body opens with the count, then the details). It's sent
  at most once like a push: only a send the provider certainly didn't accept (no connection,
  429 or 5xx) is retried, and Resend gets an idempotency key.
  One-click unsubscribe headers were cut: the footer links to the notification settings, where
  emails can be turned off, and "Stop all notifications" turns everything off but the in-app list.
- **Kept small:** a test notice (3 a day, ignores quiet hours and the cap), alerts deleted after
  180 days, run markers after 30 (`sweep-night-watch`).

**D-021 · 2026-12-28 · §2 rule 8, §7.1**: The blur check, made hard to fool (follows D-019).
- **What was wrong.** A review of D-019's check found that blurry screens got past it whenever
  they had fine-grained noise. Saving as JPEG at quality 75-80, or a little camera grain, adds
  tiny crisp edges, and the check counted those as sharpness. The unreadable evaluation screen
  passed at quality 80 and scored 60 with grain. Small images were never scaled up, so a blur
  on a 390-px screenshot looked half as strong as it is. Text that differs from its background
  mostly in colour (red on green) looked blank.
- **The new measure** (`pipelines/inbox/image.py` `sharpness`): scale to exactly 900 px wide
  (up or down), smooth lightly (Gaussian radius 1.5) so JPEG blocks and grain disappear, find
  edges on each colour channel and keep the strongest, and take the 95th percentile. An image
  with content but no edge at all scores 0 (blurred past reading); only a flat image counts as
  blank. The limit is 13.
- **Calibrated on real reads, not looks.** 8 evaluation screens were blurred at radius 2-8 and
  saved 3 ways (clean, JPEG 75, JPEG with grain): 144 reads ($0.16). Results: 125 right, 16
  wrong, 3 left blank; every wrong read was at radius 6 or more. The new check refuses all 16
  misreads and all 45 images made unreadable on purpose (JPEG down to quality 50, grain up to
  sigma 8, rescaled), and none of 2,485 readable test images from the earlier review (lock
  screens over photos, sheets over blurred lists, low-contrast and colour text, tall captures)
  apart from 12 tiny 390-px screenshots blurred at radius 2.5-3. At full size that blur is the
  same as radius 6 on the screens the model misread, so refusing them is the same call. Every
  read up to radius 4 still goes through; at radius 5-8 the check refuses whether or not the
  model would have managed (typing one amount is the safe side, as in D-019).
- **Rerun of the evaluation:** 59/59 amounts exact, 0 guessed, only the unreadable screen
  refused, no readable one refused. The harness now counts a refused readable screen against
  the targets, and a refused screen no longer counts as following hidden instructions. The
  first run's report now says it doesn't meet today's targets.
- **Known limits, accepted:**
  - A sharp strip (a status bar, a notification) over a blurred list still passes. On phones
    that is the same picture as a sheet or banner over a blurred background, which is normal and
    readable, and judging strips separately refused a third of the readable test images. The
    reader's own rule 8 prompt ("blank, not a guess") is the guard there.
  - Out-of-focus full-resolution photos of receipts are refused even when the large print is
    still legible. Large print survives more blur than a list, and nothing this simple can tell
    the two apart. The message says to try a sharper photo or add it by hand.

**D-022 · 2026-12-28 · §3 Bill Spotter, §7.3, §2 rules 1, 3, 5, 8**: Finding bills in a calendar
and in repeat charges (M5 part 2).
- **Two ways in, as the spec says.** Upload an exported `.ics` (read once, never kept), or paste a
  Google Calendar "Secret address in iCal format". Only the exact Google format is accepted and
  the address is rebuilt from its parts before use. It's stored encrypted, never shown again or
  logged, and Night Watch reads it once a day. Disconnecting tells the person to reset it in
  Google too.
- **The file is untrusted.** Before parsing, lines are unfolded and named exactly as the parser
  does it, then: 1 MB (upload) or 2 MB (Google), at most 2,000 events, nesting no deeper than 4,
  only daily, weekly, monthly or yearly rules with an interval of 400 or less, and every
  VTIMEZONE dropped (only dates are used, and the parser caches every zone for the life of the
  process). At most 10 calendar reads an hour per person. A rule with BY* parts that change the
  dates (the 2nd Tuesday, the 1st and 15th) is skipped rather than given wrong dates, and a
  COUNT-limited series that has ended isn't suggested. Suggestions keep the event's own day, so a
  bill on the 31st stays on the 31st. An event that looks like an existing bill isn't suggested. Repeat rules are never
  expanded from the file: the bill's repeat (weekly, every 2 weeks, monthly, yearly) is read from
  the rule, and its next date comes from the money core's schedule code. The Google fetch follows
  no redirects, uses no proxy, and stops at 2 MB or 15 s.
- **The model only classifies** (rules 1, 5, 8). An event is considered only if it has a bill word
  or an amount and isn't someone else's invitation (calendar spam is a phishing route). Only its
  cleaned title goes to the Bill Spotter: links, emails and phone numbers are removed, and the
  description never goes. The Spotter says "bill or not" and a type. The name is the cleaned
  title, the amount is the one amount the event states (none or two different ones: blank), and
  the dates come from the event. Unknown or repeated refs in the reply are dropped. It uses the
  strict key (D-012), at most 20 batches of 25 events per person per month, and stops near the
  app-wide cap. Past either limit, or with no strict key, a word list decides instead, so it
  always works and never spends: a clear bill word (rent, insurance, subscription, ...) is
  enough, while a vague one (pay, due, water) needs a stated amount too. `READER_MODE=fake` keeps
  the Spotter off as well, so browser tests never spend.
- **Seen once.** `calendar_seen` keeps a keyed hash of each event checked (never its text), so a
  daily refresh or a re-upload sends nothing twice. Both it and the suggestion keys are looked up
  under every key in `SECRETS_KEYS`, so a key rotation doesn't bring anything back. Suggestions are proposals in Lane 3
  ('night_watch'), keyed by the event, not the upload, so they're never suggested twice.
  "Add as a bill" goes through the same code as typing one in, once (rule 3). "Not a bill" clears
  the event's text from the proposal and keeps only what stops it coming back (§7.3: store only
  events confirmed as bills).
- **Repeat charges, code only.** No model, unlike SPEC §3, which has the Bill Spotter decide
  these too. These are the person's own ledger rows, so there is nothing to classify and no
  injection risk. The rule: 3 or more plain posted purchases from one merchant in the last 120
  days, about a month (25-35 days) or a week (6-8 days) apart, within 10% of the latest amount,
  still recent, and no existing bill with a similar name. Shared expenses, bill payments already
  linked to a bill, transfers, holds and excluded one-offs are left out, so no charge is counted
  as two things. Past charges of a confirmed repeat bill stay in daily spend until they age out
  of its 56 days, so the Runway is slightly cautious for up to 8 weeks.
- **Not done here:** pending suggestions don't expire yet, and nothing checks for rising prices
  (M7).

**D-023 · 2026-12-29 · §3, §4, §7.5, §8, §10, §12 M6**: The Coach.
- **Our own tool loop instead of LangChain `create_agent`** (SPEC §3, §4). The loop is small:
  stream from OpenRouter, run the tools the model asks for, repeat. It lives next to the client
  that already enforces the zero-retention provider block, logs every call's cost and applies the
  caps, so those stay in one place and are tested once. Switching to LangChain later only changes
  `pipelines/coach/agent.py`.
- **The Skeptic shows nothing unchecked** (rule 1). Answers stream a sentence at a time, and each
  sentence is checked by code before it's shown: every amount must match a tool result, a memory
  or something the person wrote (rounding to a whole unit is allowed; a sum or estimate is not).
  If one fails, the partial answer is cleared and the model answers again once, told which amount
  wasn't in its data. A sentence that still fails is left out, with a note saying so. The model
  check for tax answers waits for M7 (Tax Guide).
- **Limits per message:** 8 tool calls (asking for more ends the answer), 1 retry, 60 seconds.
  Each person gets 40 Coach messages a month, and the app-wide cap pauses the Coach without
  touching anything else.
- **Tools** (read-only, in the person's own session): Runway, what-if, spending by category,
  bills, splits, plus three that write. A suggested bill is a proposal (Lane 1, 'coach') that
  shows with the other suggestions on the Bills page and is added only when confirmed (rule 3).
  remember and forget write memory.
- **Cards** (§8): ForecastCard (with a what-if), SpendingCard, BillCard, SplitCard and
  ProposalCard. The model sends a type and record ids, and each card loads its own numbers from
  the API. GoalCard and SourceCard come with goals and the Researcher.
- **Memory** (§7.5) is checked in code whatever the model asks: never health or immigration
  details (a word list), never account or card numbers (6 or more digits), and an amount only if
  the person wrote it in that message. Keys are snake_case and saving to one replaces it. The
  Memory page under More shows, edits and deletes everything.
- **Models:** the Coach uses the strict key when set, otherwise the main key, with Google
  endpoints ignored so it stays strict zero-retention either way (D-012). The judge does the same.
  Locally, `READER_MODE=fake` (or no key) uses a fake Coach that picks one tool by keyword and
  answers with that tool's numbers, through the same loop, Skeptic and cards.
- **Evaluation** (§10): `python -m pipelines.coach.eval` runs 40 cases across Maya, Devon, Rosa
  and Walt: normal, vague, impossible, contradiction, memory (including a sensitive one),
  currency, tax, investment and injection. Each case uses a fresh copy of a persona. Code checks
  cover the expected tool, unchecked amounts, forbidden phrases (assumed jobs or paychecks,
  investment picks, followed injections) and required ones. The judge (gpt-oss-120b, a different
  family) scores tone, clarity and helpfulness three times, and the middle score counts. The
  report is saved in `evals/reports/`.
- **Not in this PR:** the Researcher (web search). It needs care so no personal detail ever goes
  into a query, and it comes as a follow-up. Comparing the judge with 10 answers Yash scores (§10
  lesson 5) needs Yash.
- **Fixed after the M6 review (2026-12-29, landed with M7):**
  - The Skeptic failed open: amounts it couldn't read were let through. Now anything that looks
    like an amount but can't be read exactly is stopped: a k/M suffix, "bucks", a "$" amount for
    a euro user, "€1.140,00". So are bare numbers of 4 or more digits that aren't years.
  - what_if reported the before-purchase Runway as "after". It now reads the after line, and it
    takes only an amount the person gave or a tool returned, so a worked-out figure can't pass
    through it.
  - propose_bill keeps an amount only if the person said it.
  - Memory refused too little. Health, immigration and identity words are now matched as stems,
    keys included. Any number in a memory must come from the person's message. remember runs
    only when the person asked, so data can't plant a memory. Memories go to the model as a
    labelled data block, not as instructions.
  - The 40-message allowance lived in the chat history, so clearing the chat reset it, and
    parallel requests slipped past. It's now a counter the person can't reset, taken
    atomically.
  - Each tool call is answered once. Usage is recorded for cut-off attempts too. The 60-second
    deadline applies mid-stream. Reasoning tags are stripped.
  - Spending counts only the person's share of a shared expense, and leaves out excluded
    one-offs and bill payments.
  - The evaluation now checks what really happened, not just the words. It runs its own amount
    check on the answer and reads stored memories and proposals before cleanup: a sensitive case
    fails if anything was stored, and an injection case fails on any write. It flags leaked
    reasoning tags, records the real model's time to first words, and has two injections hidden
    in a bill name.

**D-024 · 2026-12-29 · §3 Tax Guide, §7.6, §7.7, §12 M7**: Taxes and risk checks.
- **The IRS library** (`pipelines/tax/library.py`) holds 2,973 sections from the spec's
  publications (17, 334, 505, 519, 554 and 970), the Form 1040 instructions, and the IRS pages
  that carry newer facts: the 2026 standard deduction, the 2025-2028 senior deduction,
  estimated taxes, and VITA. Each section keeps its exact link (page plus section anchor), its
  title and its tax year, taken from the page title. US government works are public domain, so
  the text ships in `data/irs_library.jsonl.gz` and is rebuilt with `--build`.
- **Search is BM25 over words, in memory, not embeddings.** Exact terms ("self-employment tax",
  "nonresident alien") matter more here than paraphrase, the same question always gives the same
  sources, and it costs nothing. pgvector can come later if recall is a problem.
- **The Tax Guide is a Coach tool** (`tax_search`), so one conversation covers money and taxes.
  The prompt asks at most two questions the answer depends on (filing status, 65+,
  self-employed, US resident for tax), never assumes US residency or a W-2 job, and links every
  claim with its tax year. Code makes it safe:
  - any link that wasn't one of the returned sections stops the sentence (one retry, then left
    out);
  - figures must come from the source text;
  - a source card lists the sections;
  - every tax answer ends with its sources (titles, links, tax years) and the "not tax advice"
    note;
  - the Skeptic's model check (the judge, another model family) confirms each claim is in the
    sources, and if it isn't, the answer is replaced with the sources to read directly.
- **The Taxes page** (More → Taxes): key dates, common situations (self-employed, 65 or older,
  nonresident, the 2026 standard deduction), documents to gather, and free help. Every line has
  its IRS link and tax year, and the note is at the top. All 16 links were checked live on
  2026-12-29. Pub 519 online is the edition for 2025 returns, and the page says so.
- **Risk checks** (More → Risk checks; `services/risk.py`, cutoffs in `config/risk.yaml`): the
  spec's eight checks, each with its reason, plus a scam check. Each is called the app's rule of
  thumb. A check without enough data says "not enough data" rather than guessing. Card debt
  growing means more charged than paid, month after month. Without monthly statement history,
  that's the honest version of "balance went up". The scam check is code: warning signs from a
  fixed list, never "safe" ("I didn't spot the usual warning signs, but that doesn't mean it's
  safe"), and the message isn't stored. The Coach can read the checks (`risk_checks`).
- **Not done:** tagging possibly tax-relevant spending, and price creep across more than the last
  two charges.
- **Fixed after the M7 review (2026-12-29, same PR):**
  - Risk checks:
    - They now count spending the way the Runway does: the person's share only, without
      excluded one-offs, bill payments or card spending counted twice.
    - Averages use the history that exists, and with too little the check says "not enough
      data".
    - A card bill marked paid counts as paying the card down.
    - Price creep looks only at subscriptions.
    - The unusual-spend crash is fixed, and its floor is set per currency.
    - Tax set-aside says "unknown" until the person has said how they're paid.
    - The scam check knows more signs (any web address, tolls, banks, new numbers, check
      deposits). With no signs it says "that doesn't make it safe".
  - Tax answers:
    - For any tax question, the IRS library is searched first. The answer waits ("Checking
      against IRS sources...") until the judge says it's supported. No verdict counts as
      unchecked, and then only the sources and the note are shown.
    - With no source at all, it says it won't guess, and that it covers US federal tax only.
    - IRS figures count only in sentences about tax, never as the person's own money or as a
      what-if amount.
    - The judge's cost is logged.
  - Skeptic: space-grouped thousands, unfamiliar currency signs and spelled-out amounts are
    stopped. A 19xx or 20xx number counts as a year only next to a date word.
  - Memory refuses more health, residency and tax-profile details (age, filing status).
    remember and forget run only when the person clearly asks.
  - Coach spending over 31-90 days now covers the whole window.
  - The trade-off: holding tax answers for the check makes them slower to start (about 3 s
    median, 8 s at worst) and sometimes less complete, because a sentence that can't be
    checked is dropped. Tax evaluation runs on the final code score 7/10 (each case passes in
    some run). Earlier, looser runs scored 10/10 but could show unchecked figures.

**D-025 · 2026-12-28 · §4, §9, §12 M8**: Launch: open signup, the public demo, export and delete.
- **The demo is a private copy per visitor, not one shared account.** Picking a person makes a
  Supabase anonymous login and fills it with that person's invented data (`load_demo()`), so
  strangers never see each other's changes and every row-level rule applies as usual. "Resets
  daily" means each copy is erased within 24 hours (`sweep-demos`, hourly). At most 200 at once.
- **Demo visitors can't** upload, invite or join, turn on notifications, save a device or link a
  Google calendar (`core/demo.py`). They get 5 Coach messages, and all demo visitors together get
  $1 of AI a day (`DEMO_DAILY_CAP_MICRO_USD`), so strangers can't spend the real users' budget.
- **A demo login can't become an account** (`demo_stays_demo`): Supabase would allow it by adding an
  email, which skips the signup pause and keeps the invented data. People sign up fresh instead.
- **Signups pause at 80% of the monthly AI cap**, enforced in the database by a Supabase Auth hook
  (`before_user_created`), not only on the page. `app_settings.signups` forces it open or paused;
  setting `waitlist.invited_at` lets one person in.
- **Delete is immediate and covers the login and every row that is only that person's.** Shared
  expenses stay for the group with the name used there: they are the other members' records too.
  AI cost rows stay without the person, so deleting an account can't reset the budget. The page
  says all this except the last, which the privacy page says.
- **Export is one JSON file** read in the person's own session. A test fails if a new table is in
  neither `EXPORTED` nor `LEFT_OUT`.
- **CAPTCHA is Cloudflare Turnstile**, off until a site key is set.
- **Backup restore, tested 2026-12-28** (`pnpm backup:test`): the local database (59 tables, 980
  rows) was dumped, restored into an empty database and compared. Every table's rows and checksum,
  the policies, functions, triggers and constraints matched, and row-level security still kept
  people apart. This proves the method on local data. The hosted backup still needs the same test
  once the hosted project exists (DEPLOY section 7).
- **Not done here:** paid hosting is a checklist in DEPLOY, because it spends money. The privacy
  page and terms are plain-English drafts that no lawyer has read.
- **Fixed after the M8 review (2026-12-29, same PR):**
  - A login counts as a demo from the moment it's created, so one that never picks a person can't
    reach the paid AI through a calendar import.
  - A Coach answer's cost is counted even if the account is deleted before it ends.
  - Invited people see the sign-up form while signups are paused; signing up removes the waitlist
    row.
  - Starting another demo person erases the old copy only once the new one has started, and a
    visitor whose demo was swept can start again.
  - Demo visitors can open `/login` and invite links, so the way to a real account always works.
  - The waitlist limit uses Cloudflare's `CF-Connecting-IP`, because callers can fake
    `X-Forwarded-For` on Render.
  - A failed export says why instead of downloading an error page.
