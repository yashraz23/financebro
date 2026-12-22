-- Profiles: one per user, visible only to that user (SPEC §2 rule 6, §6).
-- Names shown to group members live on group_members, never here, so a group member can never
-- read another member's country, buffer, income pattern or notification settings.
-- Every field is optional: onboarding questions can all be skipped (SPEC §7.0).

create table public.profiles (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  country text check (country ~ '^[A-Z]{2}$'),
  home_currency text check (home_currency ~ '^[A-Z]{3}$'),
  time_zone text check (length(time_zone) <= 64),
  income_pattern text check (income_pattern in ('regular', 'varies', 'fixed', 'none')),
  help_first text check (help_first in ('spending', 'bills', 'splits', 'taxes')),
  buffer_minor bigint not null default 0 check (buffer_minor >= 0),
  quiet_hours_start time,
  quiet_hours_end time,
  notify_push boolean not null default false,
  notify_email boolean not null default false,
  age_confirmed_at timestamptz
);

create trigger profiles_set_updated_at before update on public.profiles
  for each row execute function public.set_updated_at();

alter table public.profiles enable row level security;
alter table public.profiles force row level security;
revoke all on table public.profiles from anon, authenticated, service_role;
grant select, insert, update on table public.profiles to authenticated;

create policy profiles_select_own on public.profiles for select to authenticated
  using ((select auth.uid()) = user_id);
create policy profiles_insert_own on public.profiles for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy profiles_update_own on public.profiles for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- Every new login gets an empty profile.
create function public.handle_new_user() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.profiles (user_id) values (new.id) on conflict (user_id) do nothing;
  return new;
end;
$$;

revoke execute on function public.handle_new_user() from public, anon, authenticated, service_role;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();
