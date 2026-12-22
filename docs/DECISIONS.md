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
