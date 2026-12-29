-- M8 Launch (SPEC §4 cost guard, §9, §12; DECISIONS D-025): open signup with a waitlist, a
-- private demo copy per visitor, and deleting your own account. The API still has no admin login:
-- each privileged step is one narrow SECURITY DEFINER function.

-- One row of settings. Nobody reads or writes it except the functions below and the SQL editor.
create table public.app_settings (
  id boolean primary key default true check (id),
  signups text not null default 'auto' check (signups in ('auto', 'open', 'paused')),
  -- The app-wide monthly AI cap, copied from the API's setting by signup_status().
  monthly_cap_micro_usd bigint not null default 20000000 check (monthly_cap_micro_usd > 0),
  demo_max_active integer not null default 200 check (demo_max_active >= 0)
);
insert into public.app_settings default values;
alter table public.app_settings enable row level security;
alter table public.app_settings force row level security;
revoke all on table public.app_settings from anon, authenticated, service_role;
create policy app_settings_nobody on public.app_settings for select to authenticated using (false);

create table public.waitlist (
  email text primary key check (length(email) between 3 and 254 and email = lower(email)),
  created_at timestamptz not null default now(),
  invited_at timestamptz  -- set in the SQL editor: this person may sign up while signups are paused
);
alter table public.waitlist enable row level security;
alter table public.waitlist force row level security;
revoke all on table public.waitlist from anon, authenticated, service_role;
create policy waitlist_nobody on public.waitlist for select to authenticated using (false);

-- 'auto': open until AI spending this month reaches 80% of the cap (SPEC §4).
create function public.signups_open() returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select case s.signups
    when 'open' then true
    when 'paused' then false
    else (select coalesce(sum(u.cost_micro_usd), 0) from public.llm_usage u
          where u.created_at >= date_trunc('month', now() at time zone 'utc') at time zone 'utc')
         < s.monthly_cap_micro_usd * 8 / 10
  end
  from public.app_settings s;
$$;

-- For the signup page. The API passes its own cap, so the two can't drift apart.
create function public.signup_status(p_cap bigint) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.app_settings set monthly_cap_micro_usd = p_cap
  where monthly_cap_micro_usd is distinct from p_cap and p_cap > 0;
  return public.signups_open();
end;
$$;

create function public.join_waitlist(p_email text) returns void
language sql
security definer
set search_path = ''
as $$
  insert into public.waitlist (email)
  select lower(trim(p_email))
  where not exists (select 1 from auth.users u where lower(u.email) = lower(trim(p_email)))
  on conflict do nothing;
$$;

-- A new login's profile. As before, plus: an anonymous login is a demo from its first moment, even
-- if it never loads a demo person, so the paid AI jobs skip it; and an account leaves the waitlist.
create or replace function public.handle_new_user() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.profiles (user_id, is_demo) values (new.id, coalesce(new.is_anonymous, false))
  on conflict (user_id) do nothing;
  delete from public.waitlist w where w.email = lower(new.email);
  return new;
end;
$$;

-- Supabase Auth calls this before creating any login, so a paused signup holds even for someone
-- who skips the page. Demo visitors (anonymous logins) are capped instead.
create function public.before_user_created(event jsonb) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  is_demo boolean := coalesce((event -> 'user' ->> 'is_anonymous')::boolean, false);
  address text := lower(coalesce(event -> 'user' ->> 'email', ''));
begin
  if is_demo then
    if (select count(*) from auth.users u where u.is_anonymous)
       >= (select s.demo_max_active from public.app_settings s) then
      return jsonb_build_object('error', jsonb_build_object('http_code', 429,
        'message', 'The demo is full right now. Try again in an hour.'));
    end if;
    return '{}'::jsonb;
  end if;
  if public.signups_open()
     or exists (select 1 from public.waitlist w where w.email = address and w.invited_at is not null) then
    return '{}'::jsonb;
  end if;
  return jsonb_build_object('error', jsonb_build_object('http_code', 403,
    'message', 'New signups are paused. Join the waitlist and we''ll email you.'));
end;
$$;

-- Fills a demo visitor's empty account with invented data the API generated for them. Only an
-- anonymous login may call it, once, and every row must belong to that login.
create function public.load_demo(p_profile jsonb, p_tables jsonb) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  allowed constant text[] := array['accounts', 'balance_snapshots', 'bills', 'incomes', 'groups',
    'group_members', 'recurring_expenses', 'recurring_expense_shares', 'expenses',
    'expense_shares', 'transactions', 'bill_occurrences', 'settlements'];
  item jsonb;
  tbl text;
  data jsonb;
  cols text;
begin
  if uid is null or not exists (select 1 from auth.users u where u.id = uid and u.is_anonymous) then
    raise exception 'demo data is only for demo visitors' using errcode = 'SP403';
  end if;
  perform 1 from public.profiles p where p.user_id = uid for update;
  if exists (select 1 from public.accounts a where a.user_id = uid) then
    raise exception 'this demo is already set up' using errcode = 'SP409';
  end if;
  for item in select value from jsonb_array_elements(p_tables) loop
    tbl := item ->> 'table';
    data := item -> 'rows';
    if not (tbl = any (allowed)) then
      raise exception 'unexpected demo table' using errcode = 'SP422';
    end if;
    if jsonb_array_length(data) = 0 then
      continue;
    end if;
    if exists (
      select 1 from jsonb_array_elements(data) r
      where coalesce(r ->> 'user_id', uid::text) <> uid::text
         or coalesce(r ->> 'created_by', uid::text) <> uid::text
         or (r ? 'group_id' and not exists (
               select 1 from public.groups g
               where g.id = (r ->> 'group_id')::uuid and g.created_by = uid))
    ) then
      raise exception 'demo rows must belong to the visitor' using errcode = 'SP403';
    end if;
    select string_agg(quote_ident(c.column_name), ', ' order by c.ordinal_position) into cols
    from information_schema.columns c
    where c.table_schema = 'public' and c.table_name = tbl
      and exists (select 1 from jsonb_array_elements(data) r where r ? c.column_name::text);
    execute format('insert into public.%I (%s) select %s from jsonb_populate_recordset(null::public.%I, $1)',
                   tbl, cols, cols, tbl) using data;
  end loop;
  update public.profiles set
    country = p_profile ->> 'country',
    home_currency = p_profile ->> 'home_currency',
    time_zone = p_profile ->> 'time_zone',
    income_pattern = p_profile ->> 'income_pattern',
    help_first = p_profile ->> 'help_first',
    buffer_minor = coalesce((p_profile ->> 'buffer_minor')::bigint, 0),
    age_confirmed_at = now(),
    is_demo = true
  where user_id = uid;
end;
$$;

-- What demo visitors' AI use has cost today (UTC), app-wide, so strangers can't spend the budget.
create function public.demo_spend_today() returns bigint
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(sum(l.cost_micro_usd), 0)::bigint
  from public.llm_usage l left join auth.users u on u.id = l.user_id
  where l.created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'
    and l.role in ('coach', 'judge')  -- all a demo visitor can use
    -- Deleted logins count: most are demo visitors, and leaving mustn't give the money back.
    and (u.id is null or u.is_anonymous);
$$;

-- "Delete everything": the login and every row that is only this person's, for good. Shared
-- expenses belong to the group too: other members keep them, with the name shown there, and a
-- group nobody else can sign in to goes as well (check_group_owners). The claims are cleared first
-- because those group checks repair, instead of refusing, only when nobody is signed in.
create function public.delete_my_account() returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  delete from public.waitlist w using auth.users u where u.id = uid and w.email = lower(u.email);
  perform set_config('request.jwt.claims', '', true);
  delete from auth.users where id = uid;
end;
$$;

-- Demo visitors last a day (the public demo "resets daily", SPEC §12 M8).
create function public.sweep_demos() returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  delete from auth.users u where u.is_anonymous and u.created_at < now() - interval '23 hours';
  get diagnostics removed = row_count;
  return removed;
end;
$$;
select cron.schedule('sweep-demos', '41 * * * *', 'select public.sweep_demos()');

-- Real people first, so a crowd of demo visitors can't use up the job's time.
create or replace function public.night_watch_candidates()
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
  order by p.is_demo, p.user_id;
$$;

revoke execute on function public.signups_open() from public, anon, authenticated, service_role;
revoke execute on function public.signup_status(bigint) from public, anon, authenticated, service_role;
grant execute on function public.signup_status(bigint) to api_user;
revoke execute on function public.join_waitlist(text) from public, anon, authenticated, service_role;
grant execute on function public.join_waitlist(text) to api_user;
revoke execute on function public.before_user_created(jsonb) from public, anon, authenticated, service_role;
grant usage on schema public to supabase_auth_admin;
grant execute on function public.before_user_created(jsonb) to supabase_auth_admin;
revoke execute on function public.load_demo(jsonb, jsonb) from public, anon, service_role;
grant execute on function public.load_demo(jsonb, jsonb) to authenticated;
revoke execute on function public.demo_spend_today() from public, anon, service_role;
grant execute on function public.demo_spend_today() to authenticated;
revoke execute on function public.delete_my_account() from public, anon, service_role;
grant execute on function public.delete_my_account() to authenticated;
revoke execute on function public.sweep_demos() from public, anon, authenticated, service_role;

-- A demo login can't be turned into a permanent account (Supabase Auth allows adding an email):
-- that would skip the signup pause and keep the invented data for good.
create function public.demo_stays_demo() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  raise exception 'a demo login cannot become an account' using errcode = 'SP403';
end;
$$;
revoke execute on function public.demo_stays_demo() from public, anon, authenticated, service_role;
create trigger demo_stays_demo before update of is_anonymous on auth.users
  for each row when (old.is_anonymous and not new.is_anonymous)
  execute function public.demo_stays_demo();

-- What a Coach answer cost, written after it ends. If the person deleted their account meanwhile,
-- the cost is still counted, without them: otherwise deleting mid-answer would hide the spending.
create function public.record_coach_cost(p_model text, p_provider text, p_input integer,
                                         p_output integer, p_cost bigint, p_ok boolean) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  who uuid;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  select u.id into who from auth.users u where u.id = uid for key share;
  insert into public.llm_usage (user_id, role, model, provider, input_tokens, output_tokens,
                                cost_micro_usd, ok)
  values (who, 'coach', p_model, p_provider, p_input, p_output, p_cost, p_ok);
end;
$$;
revoke execute on function public.record_coach_cost(text, text, integer, integer, bigint, boolean)
  from public, anon, service_role;
grant execute on function public.record_coach_cost(text, text, integer, integer, bigint, boolean)
  to authenticated;
