# Money app (working name in `brand.json`)

A web app for anyone who wants to know where their money goes and what's coming next. You
screenshot a payment and it logs it, it splits shared costs, warns you *before* a bill hits an
empty account, and answers money and tax questions in plain English. The full build spec is
[SPEC.md](SPEC.md); [docs/DECISIONS.md](docs/DECISIONS.md) records every place the build differs.

**Status:** milestone 0 (skeleton): repo, CI, login, database with row-level security, and demo
data for four made-up people. No money features yet; they start in milestone 1.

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
| App name only in `brand.json` | `pnpm check:brand`, `pnpm brand:rename-check` |

CI runs all of these on every pull request, plus a secret scan.

## Layout

```
apps/web     Next.js 16 web app (login, home)
apps/api     FastAPI service: auth, per-user database sessions, money core, demo data
supabase/    config, migrations with row-level security, pgTAP tests
scripts/     one-command dev, brand checks, email templates
docs/        decisions log
```
