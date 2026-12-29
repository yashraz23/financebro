# Deploying

Sections 1 to 6 set up the free private beta (SPEC §11); section 7 opens it to everyone. Supabase hosts the database and login, Render the API,
Vercel the web app. Everything below needs Yash's accounts; nothing deploys automatically.

Before anyone outside the team can sign up, the hosted project needs a real email provider:
Supabase's built-in email only delivers to project team members, 2 per hour (DECISIONS D-010).

## 1. Supabase (database and login)

1. Create a project (free plan) in the region closest to the beta testers. Save the database
   password in a password manager.
2. **Settings → API Keys:** note the publishable key (`sb_publishable_...`) and the secret key
   (`sb_secret_...`). The secret key never goes into Vercel or Render.
3. **Settings → JWT Keys:** make sure the current signing key is asymmetric (ES256 or RS256). The
   API refuses HS256 (DECISIONS D-006).
4. **Settings → Data API:** turn it off. The browser only uses Supabase to sign in (DECISIONS D-005).
5. Push the schema from this repo (it asks before touching the hosted project):

   ```powershell
   pnpm exec supabase login
   pnpm exec supabase link --project-ref <project-ref>
   pnpm exec supabase db push --remote
   ```

6. **SQL editor:** give the API's login role a strong password (it has none until you do):

   ```sql
   alter role api_user with password '<long random password>';
   ```

7. **Authentication → URL configuration:** Site URL `https://<web>.vercel.app`; redirect URL
   `https://<web>.vercel.app/auth/confirm`.
8. **Authentication → SMTP:** your email provider's SMTP settings, then raise the email rate limit.
   Do this before step 9: projects created since June 2026 can't edit email templates on the
   built-in email service. Until then, add accounts by hand (section 6).
9. **Authentication → Emails:** run `node scripts/gen-email-templates.mjs` (it puts the app name
   from `brand.json` in), then paste both bodies from `supabase/templates/`:
   - **Confirm signup:** `confirmation.html`, subject "Confirm your email address". The default
     template's link doesn't work with this app.
   - **Magic link:** `magic_link.html`, subject "Your sign-in code". Without it the email has a
     link instead of the 6-digit code the sign-in page asks for.

   Under **Sign in / Providers → Email**, keep "Confirm email" on and set the minimum password
   length to 8 with letters and digits, and the code length to 6, as in `supabase/config.jsonc`.
10. **Authentication → Attack protection:** turn on CAPTCHA with Cloudflare Turnstile and paste its
    secret key. Set the matching site key as `NEXT_PUBLIC_TURNSTILE_SITE_KEY` in Vercel **first**,
    and redeploy: once CAPTCHA is on, sign-ins without it fail.

## 2. Render (API)

1. **New → Blueprint**, pick this repo; it reads `render.yaml` (Docker, free plan, manual deploys).
2. Set the environment variables:

   | Name | Value |
   |---|---|
   | `SUPABASE_URL` | `https://<project-ref>.supabase.co` |
   | `DATABASE_URL` | `postgresql+psycopg://api_user.<project-ref>:<password>@<pooler-host>:5432/postgres?sslmode=require` |
   | `WEB_ORIGIN` | `https://<web>.vercel.app` |
   | `OPENROUTER_API_KEY` | the reader's key (see 2a). Without it uploads say reading isn't set up |
   | `OPENROUTER_API_KEY_STRICT` | optional, the writer's strict key (see 2b) |
   | `JOB_TOKEN`, `SECRETS_KEYS`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` | from `node scripts/env.mjs --hosted-keys` (see 2b) |
   | `VAPID_SUBJECT` | `mailto:` plus an address push services can contact |
   | `EMAIL_TRANSPORT`, `EMAIL_FROM`, `RESEND_API_KEY` | `resend`, a sender on your verified domain, the Resend key (see 2b) |

   Use the **session pooler** host from Supabase's Connect panel (port 5432): Render has no
   outbound IPv6, and the pooler's transaction mode can't hold the per-request role switch's
   prepared statements (DECISIONS D-005). The user is `api_user.<project-ref>`.
3. **Manual Deploy**, then open `https://<api>.onrender.com/health`, which should answer
   `{"status":"ok"}`. The free instance sleeps after 15 idle minutes; the web app shows
   "Waking up, about a minute" meanwhile.

### 2a. OpenRouter (screenshot reader, M3)

1. Create an API key just for this app, with a **monthly spending limit** (start at $10). That is
   the second lock behind the app's own cap (`LLM_MONTHLY_CAP_MICRO_USD`, default $20; SPEC §4).
2. **Privacy settings:** keep "Allow Safety Retention" on for Google. The reader runs on Google
   Vertex, which may keep classifier-flagged images up to 90 days; Yash accepted that (DECISIONS
   D-012) and the Inbox says so. With "ZDR only" every read fails with no eligible endpoint.
   Before the Coach (M6), give the other roles a separate key whose guardrail turns Safety
   Retention off, so they stay strict zero-retention.
3. Score the reader before turning it on for testers (needs the key in `apps/api/.env` locally):

   ```powershell
   cd apps/api; uv run python -m pipelines.inbox.eval
   ```

   The report lands in `evals/reports/`. Targets: amounts right >= 95%, declined or requests
   added = 0, hidden instructions followed = 0. Compare another model with `--model <id>`.
4. **Supabase → Integrations → Cron:** the migration enables pg_cron and schedules
   `sweep-upload-images` (every 5 minutes) and `cron-history-cleanup`. Check both jobs are listed.

### 2b. Night Watch (reminders, push, email, M5)

0. **Schema first.** Run `pnpm exec supabase db push --remote` (it lists the new migrations and
   asks first), then set the variables below and **Manual Deploy** the API. Without the
   migration, the notifications page fails and the job does nothing.
1. **Keys.** On your own computer run `node scripts/env.mjs --hosted-keys`. It prints a fresh
   `JOB_TOKEN`, `SECRETS_KEYS`, `VAPID_PUBLIC_KEY` and `VAPID_PRIVATE_KEY` once and saves them
   nowhere. Paste them into Render and keep `JOB_TOKEN` for step 4. Never reuse the local values.
   Changing `VAPID_*` later stops every saved device until someone turns notifications on again
   on it (the page replaces the old subscription). To rotate `SECRETS_KEYS`, put the new key
   first and keep the old one after it (`k2:...,k1:...`). Saved devices keep working and are
   still recognised; drop the old key only once every device has been saved again.
2. **Email** goes through Resend over HTTPS, because Render's free tier blocks email ports. Verify
   a sending domain in Resend, create an API key that can only send, then set
   `EMAIL_TRANSPORT=resend`, `EMAIL_FROM=notices@<your domain>` and `RESEND_API_KEY`. The email
   switch only shows in the app once all three are set. The subject
   only says how many notices there are ("2 new notices from" the app name), never names or
   amounts.
3. **Writer and Bill Spotter (optional).** `OPENROUTER_API_KEY_STRICT` is a second OpenRouter key
   whose guardrail turns Safety Retention off, so both stay strict zero-retention. Without it,
   every notice uses its plain template and a word list picks out calendar bills. The numbers
   are the same either way, because code fills them in (D-020, D-022).
4. **The hourly trigger** (Supabase SQL editor). This is a one-time setup, kept out of the
   migrations because it needs the API URL and the token:

   ```sql
   create extension if not exists pg_net;
   select vault.create_secret('https://<api>.onrender.com', 'night_watch_api_url');
   select vault.create_secret('<JOB_TOKEN from step 1>', 'night_watch_job_token');

   -- :00 wakes the free instance (about a minute); :03 runs the job; :33 is the retry.
   select cron.schedule('night-watch-wake', '0 * * * *', $$
     select net.http_get(
       url := (select decrypted_secret from vault.decrypted_secrets where name = 'night_watch_api_url') || '/health',
       timeout_milliseconds := 5000)
   $$);
   select cron.schedule('night-watch-run', '3,33 * * * *', $$
     select net.http_post(
       url := (select decrypted_secret from vault.decrypted_secrets where name = 'night_watch_api_url') || '/jobs/night-watch',
       headers := jsonb_build_object(
         'Content-Type', 'application/json',
         'X-Job-Token', (select decrypted_secret from vault.decrypted_secrets where name = 'night_watch_job_token')),
       body := '{}'::jsonb,
       timeout_milliseconds := 90000)
   $$);
   ```

   The route answers 202 straight away and does the work in the background. Running it twice is
   safe: each person gets one run a day, and each alert one push and one email. While a request
   waits to be sent, pg_net keeps its headers in `net.http_request_queue`, where any database
   login can read them. That is acceptable for the API's own token, but rotate it if a database
   login leaks. To debug, read `net._http_response` (kept 6 hours) and `cron.job_run_details`.
   The migration already schedules `sweep-night-watch` (daily at 03:17 UTC, deletes alerts older
   than 180 days and run markers older than 30 days).
5. **Free-plan hours:** with the hourly trigger, the instance is awake about 48 minutes of every
   hour, roughly 600 of the free 750 hours a month. Move to an always-on plan before strangers
   use it (SPEC §11).
6. **Check it:** sign in on a phone, open More → Notifications and reminders, turn on
   notifications and press "Send a test notice". In Supabase, check that `night-watch-wake`,
   `night-watch-run` and `sweep-night-watch` are listed under Integrations → Cron.

## 3. Vercel (web)

1. **Add New → Project**, import this repo. Root directory `apps/web`; framework Next.js. Keep
   "Include files outside the root directory" on (the app reads the repo-root `brand.json`).
2. Environment variables:

   | Name | Value |
   |---|---|
   | `NEXT_PUBLIC_SUPABASE_URL` | `https://<project-ref>.supabase.co` |
   | `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | the publishable key |
   | `API_URL` | `https://<api>.onrender.com` |
   | `NEXT_PUBLIC_API_URL` | `https://<api>.onrender.com` |
   | `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | the Turnstile site key (section 1, step 10) |
   | `ENABLE_EXPERIMENTAL_COREPACK` | `1`, so Vercel uses the pnpm version in `package.json` |

3. Deploy. Vercel Hobby is for personal, non-commercial use; budget Pro before launch (D-010).

## 4. Demo people (optional, for the M2 phone check)

The seeder refuses anything but the local stack unless you name the hosted host on purpose. Run
it from your machine with the hosted values in the shell only (never in a committed file):

```powershell
cd apps/api
$env:SUPABASE_URL = "https://<project-ref>.supabase.co"
$env:SUPABASE_SECRET_KEY = "<secret key>"
$env:ADMIN_DATABASE_URL = "postgresql+psycopg://postgres.<project-ref>:<db password>@<pooler-host>:5432/postgres?sslmode=require"
$env:ENV = "production"
$env:DEMO_SEED_REMOTE_HOST = "<project-ref>.supabase.co"
uv run python -m demo.seed
```

It creates `maya|devon|rosa|walt@demo.test` (password `demo-pass-1`). Remove them before real
testers arrive, or keep them only on a separate project. The public demo at `/demo` doesn't use them.

## 5. Smoke test on a real phone

- Open the Vercel URL, sign up, confirm the email, finish the four onboarding steps, see the Runway.
- Sign in as each demo person: the Runway reads sensibly (statuses in words, no sideways scroll).
- Type "$400 flight in 12 days" and press Bend the line: the line bends, statuses may flip.
- Inbox: upload a screenshot of a payment, check the card, add it; the image link stops working
  once everything from it is added or discarded. On Android, install the app and share a
  screenshot to it from the gallery.
- Render logs show startup lines only, no request lines (SPEC §9).

## 6. Two people on two phones (M4 done-when)

The splits check needs the deployed app and a second person who can sign in. Until the email
provider is set up (section 1, step 8), make their account by hand: **Authentication → Users →
Add user**, tick **Auto Confirm User**, and give them a password (they can also sign in with the
6-digit code once email works).

- **SQL editor:** the splits functions rely on their owner bypassing row-level security (tables
  force it, DECISIONS D-018). This must return no rows:

  ```sql
  select p.proname from pg_proc p join pg_roles r on r.oid = p.proowner
  where p.pronamespace = 'public'::regnamespace and p.prosecdef
    and not (r.rolbypassrls or r.rolsuper);
  ```

- Phone A: Splits → Start a group → add the other person by name → Invite them → send the link
  (Share, or Copy and paste it into a message).
- Phone B: open the link, sign in, tick "I'm 18 or older", join.
- Phone A adds a real shared expense; both phones show the same "Everyone's balance". Phone B
  records paying back (Settle up); both show "All settled up". Try "This payment didn't happen" on
  the other phone: it stops counting on both until it's withdrawn.

## 7. Opening to everyone (M8)

Do these in order. Steps 1 to 3 cost money or need a decision, so they are Yash's.

1. **Legal check.** Ask a professional whether the FTC Safeguards Rule applies (SPEC §9), and have
   `/privacy` and `/terms` read. Put a contact address in `brand.json` (`support_email`); both pages
   show it.
2. **Paid plans.** Check current prices first.
   - Supabase Pro: daily backups, and the project no longer pauses when idle.
   - Render: change `plan: free` in `render.yaml` to `0.5c-512mb`, so the API never sleeps.
   - Vercel Pro: Hobby is for personal, non-commercial use only.
3. **Email.** Custom SMTP on a verified domain (section 1, step 8), or strangers never get their
   confirmation email.
4. **Schema:** `pnpm exec supabase db push --remote`, then deploy the API, then the web app.
5. **Supabase → Authentication:**
   - **Hooks → Before user created:** Postgres function `public.before_user_created`. Without it, a
     paused signup only holds on the page, and the demo has no limit on visitors.
   - **Sign in / Providers:** turn on **anonymous sign-ins** (the demo).
   - **Rate limits:** anonymous sign-ins 30 an hour per address.
   - **CAPTCHA:** on (section 1, step 10).
6. **Cron:** check `sweep-demos` is listed next to the others.
7. **Test the hosted backup.** Take a dump and restore it on your computer. It holds real people's
   data, so keep it in `private/` (gitignored) and delete it afterwards. Use the **session pooler**
   address, and type the password when asked:

   ```powershell
   docker exec -it supabase_db_financebro pg_dump "postgresql://postgres.<project-ref>@<pooler-host>:5432/postgres" -Fc -n public -n auth -f /tmp/hosted.dump
   docker cp supabase_db_financebro:/tmp/hosted.dump private/hosted.dump
   docker exec supabase_db_financebro rm /tmp/hosted.dump
   pnpm backup:test --file private/hosted.dump
   Remove-Item private/hosted.dump
   ```

   A real recovery uses **Database → Backups → Restore** in Supabase, which also brings back the
   cron jobs and vault secrets that this dump leaves out.
8. **Check the waitlist limit sees real addresses.** Post to `/waitlist` six times from one
   computer: the sixth must answer 429. From another network it must still work. (It relies on
   the `CF-Connecting-IP` header from Cloudflare in front of Render.)
9. **Try it as a stranger** in a private window: open `/demo`, look around as all four people, then
   sign up with a new address, export, and delete everything.

Day to day, in the SQL editor:

```sql
update public.app_settings set signups = 'paused';  -- or 'open', or 'auto' (pause at 80% of the AI cap)
select email, created_at from public.waitlist where invited_at is null order by created_at;
update public.waitlist set invited_at = now() where email = '<address>';  -- then email them
```
