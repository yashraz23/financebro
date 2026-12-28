# apps/api

FastAPI service. Python 3.13 via uv (`.python-version`); run commands from this folder.

- `core/auth.py`: verifies Supabase login tokens against the JWKS (ES256/RS256 only). Routes get
  the caller through `Depends(current_user)` or, for database access, `Depends(get_user_db)`.
- `core/db.py`: `user_session(claims)` is the only way a user request touches the database. It
  runs `set_config('request.jwt.claims', ..., true)` then `set local role authenticated` in one
  transaction, as `api_user` (owns nothing, NOINHERIT). Never open another engine in `routes/`.
- `core/admin_db.py`: bypasses RLS. Only `demo/` and the Night Watch CLI may import it (tested).
- `pipelines/night_watch/`: the daily job (D-020). Rules are pure (`rules.py` over the Runway);
  `job.py` runs each person in their own `user_session`, writing as the `night_watch` role.
  Push endpoints must pass `push.endpoint_ok`; devices are encrypted with `core/crypto.py`.
- `money/`: pure functions only. Integer minor units, `Decimal` with explicit `quantize` for FX,
  `today` passed in (never read the clock). No imports outside stdlib and `money`.
- `demo/generate.py`: pure, deterministic demo data; `demo/seed.py` writes it to the local stack.
- Tests: `tests/money/` runs with sockets disabled. Mark anything that needs the stack `@pytest.mark.db`.
  Each db test creates fresh users and deletes them (shared users leak state between tests).
- Never log amounts, merchants, message text or request bodies (SPEC §9). 422s never echo input.
