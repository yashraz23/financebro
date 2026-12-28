-- Night Watch (M5, SPEC §7.3; DECISIONS D-020): alerts, push subscriptions, the Google calendar
-- link, and the job's bookkeeping.
--
-- The job runs each user's work as that user (core.db.user_session with the user's id), so row-
-- level security applies exactly as for a request. Reads happen as `authenticated`; the job's own
-- writes (alerts, delivery claims, run leases, low-balance state) happen after
-- `set local role night_watch`, a NOLOGIN role that only the API's login role can switch to and
-- only pipelines/night_watch does (tested). Signed-in requests can read their alerts and mark
-- them read, nothing more. The hosted API needs no login that bypasses row-level security.

-- ---- The job's role -----------------------------------------------------------------------------

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'night_watch') then
    create role night_watch nologin inherit nosuperuser nocreatedb nocreaterole nobypassrls;
  end if;
end
$$;

-- night_watch can do everything a signed-in user can (it is a member of authenticated, so the
-- same policies and auth.uid() apply), plus the job-only writes granted below.
grant authenticated to night_watch;
grant night_watch to api_user;

-- ---- Profile settings ---------------------------------------------------------------------------

-- Lock screens are seen by others: notifications say "A bill is due in 3 days" unless the user
-- turns amounts and names on. is_demo: demo people get in-app notices only (no push, email or
-- model calls); set by demo seeding.
alter table public.profiles
  add column notify_show_amounts boolean not null default false,
  add column is_demo boolean not null default false;

-- ---- Alerts -------------------------------------------------------------------------------------

create table public.alerts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  local_date date not null,  -- the user's own day the alert belongs to
  type text not null check (type in (
    'bill_due', 'bill_overdue', 'bill_checkin', 'low_balance', 'test'
  )),
  key text not null check (length(key) between 1 and 200),
  severity text not null check (severity in ('info', 'warning', 'urgent')),
  status text check (status in ('clear', 'tight', 'trouble')),
  title text not null check (length(title) between 1 and 120),
  body text not null check (length(body) between 1 and 600),
  -- What a lock screen may show: no amounts or names, and the version with them (opt-in).
  short_text text not null check (length(short_text) between 1 and 160),
  short_text_full text check (length(short_text_full) between 1 and 160),
  data jsonb not null default '{}'::jsonb,
  bill_id uuid,  -- for "Mark paid" on a check-in; the bills route checks ownership
  read_at timestamptz,
  push_claimed_at timestamptz,
  push_sent_at timestamptz,
  push_skipped_at timestamptz,
  email_claimed_at timestamptz,
  email_sent_at timestamptz,
  unique (user_id, key)
);

create index alerts_user_idx on public.alerts (user_id, created_at desc);

-- How a user's money looked when they were last warned: a new low-balance alert only when it
-- gets worse (SPEC §7.3), reset after 3 clear runs in a row.
create table public.alert_state (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique default auth.uid() references auth.users (id) on delete cascade,
  updated_at timestamptz not null default now(),
  low_rank smallint not null default 0 check (low_rank between 0 and 3),  -- clear, cautious, tight, trouble
  low_since date,
  clear_runs smallint not null default 0 check (clear_runs >= 0)
);

-- One lease per user per local day: one process works on a user at a time, a crashed run is
-- retried once the lease expires, and a finished day isn't run again.
create table public.night_watch_runs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  local_date date not null,
  started_at timestamptz not null default now(),
  lease_until timestamptz not null,
  finished_at timestamptz,
  unique (user_id, local_date)
);

-- At most 2 pushes per user per local day, counted atomically (SPEC §7.3).
create table public.push_days (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  local_date date not null,
  sent smallint not null default 0 check (sent between 0 and 2),
  unique (user_id, local_date)
);

-- ---- Push subscriptions -------------------------------------------------------------------------
-- A browser's push endpoint belongs to the device, not to a login: endpoint_hash (an HMAC) is
-- unique across all users, and claiming it removes any other user's row, so a shared phone only
-- ever gets the notices of whoever turned them on last. The endpoint and keys are encrypted
-- (they are credentials) and never returned to the browser.

create table public.push_subscriptions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  endpoint_hash bytea not null unique check (length(endpoint_hash) = 32),
  endpoint_enc text not null check (length(endpoint_enc) <= 4000),
  keys_enc text not null check (length(keys_enc) <= 1000),
  device_label text check (length(device_label) <= 60),
  last_ok_at timestamptz,
  failures smallint not null default 0 check (failures >= 0)
);

create index push_subscriptions_user_idx on public.push_subscriptions (user_id);

-- p_hashes: this device's endpoint hashed under every key in the ring, the current key first, so
-- a device saved before a key rotation is still found (and moved, or replaced).
create function public.claim_push_subscription(
  p_hashes bytea[], p_endpoint_enc text, p_keys_enc text, p_label text
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  sub_id uuid;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  if coalesce(cardinality(p_hashes), 0) not between 1 and 8 then
    raise exception 'bad device' using errcode = 'SP422';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('push:' || encode(p_hashes[1], 'hex'), 0));
  if (select count(*) from public.push_subscriptions s
      where s.user_id = uid and s.endpoint_hash <> all(p_hashes)) >= 5 then
    raise exception 'too many devices' using errcode = 'SP409';
  end if;
  delete from public.push_subscriptions where endpoint_hash = any(p_hashes);  -- any user's, this device
  insert into public.push_subscriptions (user_id, endpoint_hash, endpoint_enc, keys_enc, device_label)
  values (uid, p_hashes[1], p_endpoint_enc, p_keys_enc, p_label)
  returning id into sub_id;
  return sub_id;
end;
$$;

-- The address the user signed up with, once confirmed. Only the job may ask (no route accepts a
-- recipient address).
create function public.notification_email() returns text
language sql
stable
security definer
set search_path = ''
as $$
  select u.email::text from auth.users u
  where u.id = (select auth.uid()) and u.email_confirmed_at is not null;
$$;

-- Users the job may look at: confirmed 18 or older, with an account or a bill. Only the API's
-- login role calls this, before switching to any user; it returns no money data.
create function public.night_watch_candidates()
returns table (user_id uuid, time_zone text, quiet_start time, quiet_end time, is_demo boolean)
language sql
stable
security definer
set search_path = ''
as $$
  select p.user_id, p.time_zone, p.quiet_hours_start, p.quiet_hours_end, p.is_demo
  from public.profiles p
  where p.age_confirmed_at is not null
    and (exists (select 1 from public.accounts a where a.user_id = p.user_id and a.archived_at is null)
         or exists (select 1 from public.bills b where b.user_id = p.user_id and b.archived_at is null))
  order by p.user_id;
$$;

revoke execute on function public.claim_push_subscription(bytea[], text, text, text)
  from public, anon, service_role;
grant execute on function public.claim_push_subscription(bytea[], text, text, text) to authenticated;
revoke execute on function public.notification_email() from public, anon, authenticated, service_role;
grant execute on function public.notification_email() to night_watch;
revoke execute on function public.night_watch_candidates() from public, anon, authenticated, service_role;
grant execute on function public.night_watch_candidates() to api_user;

-- ---- Calendar -----------------------------------------------------------------------------------
-- The Google "secret address" is stored encrypted (it reads the whole calendar) and never sent
-- back to the browser. Uploaded .ics files are never kept. calendar_seen holds only HMACs of
-- events already looked at, so the model never sees the same event twice (SPEC §7.3: store only
-- events confirmed as bills; the suggestions themselves are proposals).

create table public.calendar_sources (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  kind text not null default 'google' check (kind = 'google'),
  url_enc text not null check (length(url_enc) <= 2000),
  label text check (length(label) <= 60),
  last_attempt_on date,
  last_fetched_at timestamptz,
  last_error_code text check (length(last_error_code) <= 40),
  unique (user_id, kind)
);

create table public.calendar_seen (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  seen_at timestamptz not null default now(),
  fingerprint bytea not null check (length(fingerprint) = 32),
  unique (user_id, fingerprint)
);

-- The Bill Spotter's calls are logged like every other model call.
alter table public.llm_usage drop constraint llm_usage_role_check;
alter table public.llm_usage
  add constraint llm_usage_role_check check (role in ('coach', 'reader', 'writer', 'judge', 'spotter'));

-- ---- Privileges and policies --------------------------------------------------------------------

alter table public.alerts enable row level security;
alter table public.alerts force row level security;
revoke all on table public.alerts from anon, authenticated, service_role, night_watch;
grant select on table public.alerts to authenticated;
grant update (read_at) on table public.alerts to authenticated;
grant insert (local_date, type, key, severity, status, title, body, short_text, short_text_full,
              data, bill_id)
  on table public.alerts to night_watch;
grant update (push_claimed_at, push_sent_at, push_skipped_at, email_claimed_at, email_sent_at)
  on table public.alerts to night_watch;
create policy alerts_select_own on public.alerts for select to authenticated
  using ((select auth.uid()) = user_id);
create policy alerts_update_own on public.alerts for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy alerts_insert_job on public.alerts for insert to night_watch
  with check ((select auth.uid()) = user_id);

alter table public.alert_state enable row level security;
alter table public.alert_state force row level security;
revoke all on table public.alert_state from anon, authenticated, service_role, night_watch;
grant select on table public.alert_state to night_watch;
grant insert (low_rank, low_since, clear_runs) on table public.alert_state to night_watch;
grant update (updated_at, low_rank, low_since, clear_runs) on table public.alert_state to night_watch;
create policy alert_state_job on public.alert_state for all to night_watch
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.night_watch_runs enable row level security;
alter table public.night_watch_runs force row level security;
revoke all on table public.night_watch_runs from anon, authenticated, service_role, night_watch;
grant select on table public.night_watch_runs to night_watch;
grant insert (local_date, lease_until) on table public.night_watch_runs to night_watch;
grant update (started_at, lease_until, finished_at) on table public.night_watch_runs to night_watch;
create policy night_watch_runs_job on public.night_watch_runs for all to night_watch
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.push_days enable row level security;
alter table public.push_days force row level security;
revoke all on table public.push_days from anon, authenticated, service_role, night_watch;
grant select on table public.push_days to night_watch;
grant insert (local_date, sent) on table public.push_days to night_watch;
grant update (sent) on table public.push_days to night_watch;
create policy push_days_job on public.push_days for all to night_watch
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.push_subscriptions enable row level security;
alter table public.push_subscriptions force row level security;
revoke all on table public.push_subscriptions from anon, authenticated, service_role, night_watch;
grant select (id, user_id, created_at, endpoint_hash, device_label, last_ok_at)
  on table public.push_subscriptions to authenticated;
grant delete on table public.push_subscriptions to authenticated;
grant select on table public.push_subscriptions to night_watch;
grant update (last_ok_at, failures) on table public.push_subscriptions to night_watch;
create policy push_subscriptions_select_own on public.push_subscriptions for select to authenticated
  using ((select auth.uid()) = user_id);
create policy push_subscriptions_delete_own on public.push_subscriptions for delete to authenticated
  using ((select auth.uid()) = user_id);
create policy push_subscriptions_update_job on public.push_subscriptions for update to night_watch
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.calendar_sources enable row level security;
alter table public.calendar_sources force row level security;
revoke all on table public.calendar_sources from anon, authenticated, service_role, night_watch;
grant select (id, user_id, created_at, kind, label, last_attempt_on, last_fetched_at, last_error_code)
  on table public.calendar_sources to authenticated;
grant insert (kind, url_enc, label) on table public.calendar_sources to authenticated;
grant delete on table public.calendar_sources to authenticated;
grant select on table public.calendar_sources to night_watch;
grant update (last_attempt_on, last_fetched_at, last_error_code)
  on table public.calendar_sources to night_watch;
create policy calendar_sources_select_own on public.calendar_sources for select to authenticated
  using ((select auth.uid()) = user_id);
create policy calendar_sources_insert_own on public.calendar_sources for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy calendar_sources_delete_own on public.calendar_sources for delete to authenticated
  using ((select auth.uid()) = user_id);
create policy calendar_sources_update_job on public.calendar_sources for update to night_watch
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.calendar_seen enable row level security;
alter table public.calendar_seen force row level security;
revoke all on table public.calendar_seen from anon, authenticated, service_role, night_watch;
grant select (fingerprint) on table public.calendar_seen to authenticated;
grant insert (fingerprint) on table public.calendar_seen to authenticated;
create policy calendar_seen_own on public.calendar_seen for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- ---- Housekeeping -------------------------------------------------------------------------------
-- Old notices and bookkeeping go (the free database is 500 MB). No outside calls: the hourly
-- Night Watch trigger is set up by hand on the hosted project (docs/DEPLOY.md), never here.

create function public.sweep_night_watch() returns void
language sql
security definer
set search_path = ''
as $$
  delete from public.alerts where created_at < now() - interval '180 days';
  delete from public.night_watch_runs where started_at < now() - interval '30 days';
  delete from public.push_days where local_date < current_date - 7;
$$;

revoke execute on function public.sweep_night_watch() from public, anon, authenticated, service_role;

select cron.schedule('sweep-night-watch', '17 3 * * *', 'select public.sweep_night_watch()');
