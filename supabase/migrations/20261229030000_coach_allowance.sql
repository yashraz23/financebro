-- Coach follow-up (DECISIONS D-023): the monthly message allowance is counted where the person
-- can't reset it. Clearing the chat used to delete the rows it was counted from, and parallel
-- requests all passed the check before any was counted. Now one row per person and month, only
-- ever increased, through a function that takes the slot atomically.
create table public.coach_usage (
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  month date not null,
  messages integer not null default 0 check (messages >= 0),
  primary key (user_id, month)
);
alter table public.coach_usage enable row level security;
alter table public.coach_usage force row level security;
revoke all on table public.coach_usage from anon, authenticated, service_role;
grant select on table public.coach_usage to authenticated;
create policy coach_usage_select_own on public.coach_usage for select to authenticated
  using ((select auth.uid()) = user_id);

-- True and counted if the caller has a message left this month (UTC), false otherwise.
create function public.take_coach_message(p_limit integer) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  month_start date := (date_trunc('month', now() at time zone 'utc'))::date;
  taken integer;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  insert into public.coach_usage as u (user_id, month, messages)
  values (uid, month_start, 1)
  on conflict (user_id, month) do update set messages = u.messages + 1
    where u.messages < p_limit
  returning messages into taken;
  return taken is not null;
end;
$$;
revoke execute on function public.take_coach_message(integer) from public, anon, service_role;
grant execute on function public.take_coach_message(integer) to authenticated;
