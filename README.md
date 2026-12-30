# Money app (working name in `brand.json`)

A web app that shows where your money goes and what's coming next. It never connects to a bank and
can't move money: you add things by typing, by screenshot or from a calendar.

![The home screen for a made-up student: her balance, a warning that it runs low before payday, and a 35-day forecast line](docs/images/runway.png)

## Demo

<img src="docs/images/demo.gif" width="320" alt="A 24-second walk through the app as a made-up student: the 35-day balance forecast, trying a $400 flight, adding a payment from a screenshot, splitting costs with roommates, and asking the Coach">

Maya is made up, and so is all her data. The recording uses the stand-in AI from the tests, so the
screenshot reading and the Coach's wording aren't from a live model. The numbers come from the app's
own code. To try it yourself, [run it on your computer](#run-it-windows-macos-or-linux).

## What it does

- **Runway:** your balance for the next 35 days, with every bill and payday on it, and a warning
  before a bill hits an empty account. Type "$400 flight in 12 days" to see the line bend.
- **Inbox:** screenshot a payment and it reads the details; you confirm before anything is saved.
- **Splits:** shared costs in a group, who owes whom, and a short list of payments to settle up.
- **Night Watch:** reminders by phone or email, and bills found in your calendar.
- **Coach:** answers questions about your money. Code works out the numbers, and a checker stops any
  figure that isn't in them.
- **Taxes and risk checks:** US federal tax answers linked to IRS pages, and simple checks such as
  "is card debt growing?".
- **Demo mode:** look around as one of four made-up people at `/demo`, with no sign-up.
- **Your data:** export everything in one file, or delete it all.

**Status:** all the milestones in [SPEC.md](SPEC.md) are built. It isn't hosted anywhere:
[docs/DEPLOY.md](docs/DEPLOY.md) explains how to put it online. [docs/DECISIONS.md](docs/DECISIONS.md)
records every place the build differs from the spec.

## How it works

Next.js web app → FastAPI service → Postgres (Supabase) with row-level security.

- **Code does the math, never the AI.** Money is whole cents in tested Python (`apps/api/money/`).
- **The AI proposes, you confirm.** It can't change your records, move money or message anyone.
- **Each person sees only their own data.** The database enforces it, and tests check it for every
  table and every API route.

## Run it (Windows, macOS or Linux)

You need Node 22+ (24 recommended), pnpm 11, [uv](https://docs.astral.sh/uv/), and Docker Desktop
with about 5 GB free.

```powershell
pnpm install
pnpm dev
```

`pnpm dev` starts Docker if it isn't running, then the local Supabase stack (database, login and a
test email inbox), applies migrations, seeds demo data the first time, and runs the web app on
http://localhost:3000 and the API on http://localhost:8000.

Sign in as any of the made-up demo people with password `demo-pass-1`:

| Login | Who |
|---|---|
| `maya@demo.test` | Student, part-time job, three roommates |
| `devon@demo.test` | Salaried parent, mortgage, two credit cards |
| `rosa@demo.test` | Freelancer, irregular income, sets money aside for taxes |
| `walt@demo.test` | Retired, fixed pensions, pays in euros |

New sign-ups get a confirmation email in the local inbox at http://127.0.0.1:54324. All demo data
is invented, and nothing in this repo is real financial data.

## Tests

| What | Command |
|---|---|
| Web lint, types, unit tests | `pnpm --filter web lint`, `pnpm --filter web typecheck`, `pnpm --filter web test` |
| API lint, types, offline tests | in `apps/api`: `uv run ruff check .`, `uv run mypy .`, `uv run pytest -m "not db"` |
| Row-level security (SQL) | `pnpm db:test` |
| API isolation against the database | in `apps/api`: `uv run pytest -m db` |
| Browser tests at 390px and 1280px | `pnpm --filter web e2e` |
| A backup can be restored | `pnpm backup:test` |
| App name only in `brand.json` | `pnpm check:brand`, `pnpm brand:rename-check` |

CI runs all of these on every pull request, plus a secret scan.

## Layout

```
apps/web     Next.js 16 web app
apps/api     FastAPI service: money core, AI pipelines, reminders, demo data
supabase/    config, migrations with row-level security, pgTAP tests
evals/       made-up screenshots and questions that score the AI features
scripts/     one-command dev, backup test, brand checks, email templates
docs/        decisions, deploy guide, money rules
```
