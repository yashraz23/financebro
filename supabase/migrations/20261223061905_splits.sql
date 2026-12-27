-- Splits (M4, SPEC §7.2; DECISIONS D-018): creating groups, guests, invites, leaving, the group's
-- history, soft deletes, disputes and repeating shared bills.
--
-- Rule 6: a group's members see its shared expenses and nothing else. Everything here is
-- group-owned (group_id) and readable only through public.is_group_member(group_id).
-- Anything that changes who is in a group goes through a SECURITY DEFINER function with an empty
-- search_path that checks the caller itself and locks the group row first (group, then seat,
-- then invite), so two of them can't race. postgres has BYPASSRLS, so those functions see the rows
-- they need; rls_catalog.test.sql checks that.
-- Errors use SQLSTATEs the API maps to HTTP, with messages that never carry amounts or names:
-- SP403 not allowed, SP404 not found (or not yours to see), SP409 a conflict the user can fix,
-- SP410 an invite that no longer works.

-- ---- New columns --------------------------------------------------------------------------------

-- Who added a row, as a seat in the group (so "added by" survives someone leaving). Set by a
-- trigger from the caller's seat, never by the API.
alter table public.expenses add column created_by_member_id uuid;
alter table public.expenses
  add constraint expenses_created_by_member_fk
  foreign key (created_by_member_id, group_id) references public.group_members (id, group_id);
alter table public.settlements add column created_by_member_id uuid;
alter table public.settlements
  add constraint settlements_created_by_member_fk
  foreign key (created_by_member_id, group_id) references public.group_members (id, group_id);

-- Settlements are deleted softly, like expenses, so the history keeps them.
alter table public.settlements add column deleted_at timestamptz;

-- A seat whose person left or was removed (it is a guest again, with the same name and history).
alter table public.group_members add column left_at timestamptz;

-- ---- Helpers ------------------------------------------------------------------------------------

-- The caller's seat in a group, or null.
create function public.my_seat(gid uuid) returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select m.id from public.group_members m
  where m.group_id = gid and m.user_id = (select auth.uid());
$$;

-- Whether anyone other than the caller holds a seat with a login in this group. Only delete_group
-- uses it (signed-in users can't call it: it answers for any group id).
create function public.group_has_other_logins(gid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.group_members m
    where m.group_id = gid and m.user_id is not null
      and m.user_id is distinct from (select auth.uid())
  );
$$;

-- Whether a date is one of a repeat's dates. A check, not a second schedule: the API works out
-- the dates with money.schedule and a test checks every date it produces passes this.
create function public.is_repeat_date(freq text, anchor date, d date) returns boolean
language sql
immutable
set search_path = ''
as $$
  select d >= anchor and case freq
    when 'weekly' then (d - anchor) % 7 = 0
    when 'biweekly' then (d - anchor) % 14 = 0
    when 'monthly' then
      extract(day from d)::integer = least(
        extract(day from anchor)::integer,
        extract(day from (date_trunc('month', d::timestamp) + interval '1 month - 1 day'))::integer
      )
    else false
  end;
$$;

revoke execute on function public.my_seat(uuid) from public, anon, service_role;
revoke execute on function public.group_has_other_logins(uuid) from public, anon, authenticated, service_role;
revoke execute on function public.is_repeat_date(text, date, date) from public, anon, service_role;
grant execute on function public.my_seat(uuid) to authenticated;
grant execute on function public.is_repeat_date(text, date, date) to authenticated;

-- ---- Repeating shared bills ---------------------------------------------------------------------
-- A repeat holds its split already worked out by the money core (the amount is fixed), so posting
-- a date copies numbers and does no math (SPEC §2 rule 1).

create table public.recurring_expenses (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  created_by_member_id uuid,
  payer_member_id uuid not null,
  description text not null check (length(description) between 1 and 120),
  total_minor bigint not null check (total_minor > 0 and total_minor <= 10000000000000),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  split_method text not null check (split_method in ('equal', 'exact', 'percent', 'shares')),
  freq text not null check (freq in ('weekly', 'biweekly', 'monthly')),
  anchor_date date not null,
  ended_at timestamptz,
  -- The first date that no longer posts: the stopper's own local date (so a bill stopped in the
  -- evening west of UTC doesn't post again the next morning), or the day someone in it left.
  ended_on date,
  last_posted_on date,
  unique (id, group_id),
  foreign key (payer_member_id, group_id) references public.group_members (id, group_id),
  foreign key (created_by_member_id, group_id) references public.group_members (id, group_id)
);

create index recurring_expenses_group_idx on public.recurring_expenses (group_id);

create table public.recurring_expense_shares (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null,
  created_at timestamptz not null default now(),
  recurring_id uuid not null,
  member_id uuid not null,
  amount_minor bigint not null check (amount_minor >= 0),
  weight integer check (weight > 0),
  unique (recurring_id, member_id),
  foreign key (recurring_id, group_id)
    references public.recurring_expenses (id, group_id) on delete cascade,
  foreign key (member_id, group_id) references public.group_members (id, group_id)
);

-- A posted date is an ordinary expense that remembers its repeat. Only post_recurring_expense sets
-- recurring_id (no grant), and each date posts once.
alter table public.expenses add column recurring_id uuid;
alter table public.expenses
  add constraint expenses_recurring_fk
  foreign key (recurring_id, group_id) references public.recurring_expenses (id, group_id);
create unique index expenses_recurring_once
  on public.expenses (recurring_id, occurred_on) where recurring_id is not null;

-- ---- Invites (invite by link) -------------------------------------------------------------------
-- A link is for one guest seat, works once, and expires after 7 days. The API hashes the token
-- (SHA-256) and only the hash ever reaches the database; the raw token is shown once to the owner
-- who made it. Invites aren't history, so they go with their seat.

create table public.group_invites (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  member_id uuid not null,
  token_hash bytea not null unique check (length(token_hash) = 32),
  expires_at timestamptz not null default now() + interval '7 days',
  used_at timestamptz,
  used_by uuid references auth.users (id) on delete set null,
  revoked_at timestamptz,
  foreign key (member_id, group_id)
    references public.group_members (id, group_id) on delete cascade
);

create unique index group_invites_one_open_per_seat
  on public.group_invites (member_id) where used_at is null and revoked_at is null;

-- When the person who made a link deletes their account, the foreign key clears created_by; the
-- link stops for good right then (seat triggers run too late to find it by its maker).
create function public.invite_maker_gone() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if old.created_by is not null and new.created_by is null and new.used_at is null then
    new.revoked_at := coalesce(new.revoked_at, now());
  end if;
  return new;
end;
$$;

revoke execute on function public.invite_maker_gone() from public, anon, authenticated, service_role;

create trigger group_invites_maker_gone
  before update of created_by on public.group_invites
  for each row execute function public.invite_maker_gone();

-- ---- The group's history ------------------------------------------------------------------------
-- Append-only, and written only by the SECURITY DEFINER triggers below, so a change can't skip it
-- and nobody can edit or forge an entry. Snapshots hold group-visible fields only (member ids,
-- never user ids). expense_id, settlement_id, member_id and recurring_id are plain references with
-- no foreign keys, so history never blocks deleting a guest seat; only the group owns the rows.

create table public.group_activity (
  id uuid primary key default gen_random_uuid(),
  seq bigint generated always as identity unique,
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  actor_member_id uuid,
  action text not null check (action in (
    'group_created', 'group_renamed', 'simplify_on', 'simplify_off',
    'member_added', 'member_joined', 'member_left', 'member_removed', 'member_renamed',
    'member_role', 'member_deleted',
    'expense_added', 'expense_edited', 'expense_deleted',
    'settlement_recorded', 'settlement_disputed', 'settlement_undisputed', 'settlement_deleted',
    'repeat_added', 'repeat_stopped', 'repeat_posted'
  )),
  expense_id uuid,
  settlement_id uuid,
  member_id uuid,
  recurring_id uuid,
  snapshot jsonb not null default '{}'::jsonb
);

create index group_activity_group_idx on public.group_activity (group_id, seq desc);
create index group_activity_expense_idx on public.group_activity (expense_id, seq desc)
  where expense_id is not null;

-- Writes one history row, unless the group is being deleted (a cascade).
create function public.write_activity(
  gid uuid, actor uuid, act text, snap jsonb,
  p_expense uuid default null, p_settlement uuid default null,
  p_member uuid default null, p_recurring uuid default null
) returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (select 1 from public.groups g where g.id = gid) then
    return;
  end if;
  insert into public.group_activity
    (group_id, actor_member_id, action, snapshot, expense_id, settlement_id, member_id, recurring_id)
  values (gid, actor, act, coalesce(snap, '{}'::jsonb), p_expense, p_settlement, p_member, p_recurring);
end;
$$;

-- An expense as the group sees it, shares in seat order. History rows store exactly this.
create function public.expense_snapshot(eid uuid) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select jsonb_build_object(
    'description', e.description,
    'total_minor', e.total_minor,
    'currency', e.currency,
    'payer_member_id', e.payer_member_id,
    'split_method', e.split_method,
    'occurred_on', e.occurred_on,
    'deleted', e.deleted_at is not null,
    'shares', (
      select coalesce(jsonb_agg(jsonb_build_object(
               'member_id', s.member_id, 'amount_minor', s.amount_minor, 'weight', s.weight)
             order by m.position), '[]'::jsonb)
      from public.expense_shares s
      join public.group_members m on m.id = s.member_id
      where s.expense_id = e.id
    )
  )
  from public.expenses e where e.id = eid;
$$;

revoke execute on function public.write_activity(uuid, uuid, text, jsonb, uuid, uuid, uuid, uuid)
  from public, anon, authenticated, service_role;
revoke execute on function public.expense_snapshot(uuid) from public, anon, authenticated, service_role;

-- ---- Checks and history, by trigger -------------------------------------------------------------

-- Expenses and their shares are checked and logged at commit, from the final state, by one
-- deferred constraint trigger on both tables. Every path (adding, editing, replacing shares,
-- deleting softly, posting a repeat) is covered: an expense needs at least one share, the shares
-- add up exactly to the total, and each share has the total's sign or is 0. The check runs on every
-- event; logging writes a row only when the snapshot differs from that expense's latest one, so
-- nothing the caller can set skips either (no flags, no settings).
create function public.check_and_log_expense() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  eid uuid;
  e public.expenses;
  share_count integer;
  share_sum numeric;
  wrong_sign integer;
  snap jsonb;
  prev jsonb;
  act text;
begin
  if tg_table_name = 'expenses' then
    eid := new.id;
  elsif tg_op = 'DELETE' then
    eid := old.expense_id;
  else
    eid := new.expense_id;
  end if;

  select * into e from public.expenses x where x.id = eid;
  if not found then
    return null;  -- only a group delete removes expenses, and then there's nothing to check
  end if;

  select count(*), coalesce(sum(s.amount_minor), 0),
         count(*) filter (where s.amount_minor <> 0 and sign(s.amount_minor) <> sign(e.total_minor))
    into share_count, share_sum, wrong_sign
    from public.expense_shares s where s.expense_id = eid;
  if share_count = 0 or share_sum <> e.total_minor or wrong_sign > 0 then
    raise exception 'the shares of a shared expense must add up exactly to its total'
      using errcode = '23514';
  end if;

  snap := public.expense_snapshot(eid);
  select a.snapshot into prev from public.group_activity a
  where a.expense_id = eid order by a.seq desc limit 1;
  if prev is not null and prev = snap then
    return null;
  end if;

  if prev is null then
    act := case when e.recurring_id is not null then 'repeat_posted' else 'expense_added' end;
  elsif (snap ->> 'deleted')::boolean and not coalesce((prev ->> 'deleted')::boolean, false) then
    act := 'expense_deleted';
  else
    act := 'expense_edited';
  end if;

  perform public.write_activity(
    e.group_id,
    case when act = 'repeat_posted' then null else public.my_seat(e.group_id) end,
    act, snap, p_expense => eid, p_recurring => e.recurring_id
  );
  return null;
end;
$$;

create constraint trigger expenses_check_and_log
  after insert or update of description, total_minor, currency, payer_member_id, split_method,
    occurred_on, deleted_at
  on public.expenses
  deferrable initially deferred
  for each row execute function public.check_and_log_expense();

create constraint trigger expense_shares_check_and_log
  after insert or update or delete on public.expense_shares
  deferrable initially deferred
  for each row execute function public.check_and_log_expense();

-- A repeat's stored split adds up too, and adding one is logged once.
create function public.check_and_log_recurring() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  rid uuid;
  r public.recurring_expenses;
  share_count integer;
  share_sum numeric;
begin
  if tg_table_name = 'recurring_expenses' then rid := new.id; else rid := new.recurring_id; end if;
  select * into r from public.recurring_expenses x where x.id = rid;
  if not found then
    return null;
  end if;
  select count(*), coalesce(sum(s.amount_minor), 0) into share_count, share_sum
    from public.recurring_expense_shares s where s.recurring_id = rid;
  if share_count = 0 or share_sum <> r.total_minor then
    raise exception 'the shares of a repeating expense must add up exactly to its total'
      using errcode = '23514';
  end if;
  if not exists (select 1 from public.group_activity a
                 where a.recurring_id = rid and a.action = 'repeat_added') then
    perform public.write_activity(
      r.group_id, r.created_by_member_id, 'repeat_added',
      jsonb_build_object('description', r.description, 'total_minor', r.total_minor,
                         'currency', r.currency, 'freq', r.freq, 'anchor_date', r.anchor_date,
                         'payer_member_id', r.payer_member_id, 'split_method', r.split_method),
      p_recurring => rid);
  end if;
  return null;
end;
$$;

create constraint trigger recurring_expenses_check_and_log
  after insert on public.recurring_expenses
  deferrable initially deferred
  for each row execute function public.check_and_log_recurring();

create constraint trigger recurring_expense_shares_check_and_log
  after insert on public.recurring_expense_shares
  deferrable initially deferred
  for each row execute function public.check_and_log_recurring();

-- Stamps who added a row as their seat. A posted repeat date has no person behind it.
create function public.stamp_creator_seat() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if tg_table_name = 'expenses' then
    if new.recurring_id is not null then
      new.created_by_member_id := null;
      return new;
    end if;
  end if;
  if (select auth.uid()) is not null then
    new.created_by_member_id := public.my_seat(new.group_id);
  end if;  -- with no login (demo seeding) the given value stands
  return new;
end;
$$;

create trigger expenses_stamp_creator before insert on public.expenses
  for each row execute function public.stamp_creator_seat();
create trigger settlements_stamp_creator before insert on public.settlements
  for each row execute function public.stamp_creator_seat();
create trigger recurring_expenses_stamp_creator before insert on public.recurring_expenses
  for each row execute function public.stamp_creator_seat();

-- A soft delete is stamped now() and is final; it can't be backdated or undone.
create function public.soft_delete_is_final() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if old.deleted_at is not null and new.deleted_at is distinct from old.deleted_at then
    raise exception 'a deleted entry stays deleted' using errcode = 'SP409';
  end if;
  if new.deleted_at is not null and old.deleted_at is null then
    new.deleted_at := now();
  end if;
  return new;
end;
$$;

create trigger expenses_soft_delete before update of deleted_at on public.expenses
  for each row execute function public.soft_delete_is_final();
create trigger settlements_soft_delete before update of deleted_at on public.settlements
  for each row execute function public.soft_delete_is_final();

-- Settlements: recorded, disputed, dispute withdrawn, deleted.
create function public.log_settlement() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  snap jsonb;
  act text;
begin
  snap := jsonb_build_object(
    'from_member_id', new.from_member_id, 'to_member_id', new.to_member_id,
    'amount_minor', new.amount_minor, 'currency', new.currency,
    'method_note', new.method_note, 'occurred_on', new.occurred_on,
    'status', new.status, 'deleted', new.deleted_at is not null);
  if tg_op = 'INSERT' then
    act := 'settlement_recorded';
  elsif new.deleted_at is not null and old.deleted_at is null then
    act := 'settlement_deleted';
  elsif new.status = 'disputed' and old.status <> 'disputed' then
    act := 'settlement_disputed';
  elsif new.status = 'recorded' and old.status = 'disputed' then
    act := 'settlement_undisputed';
  else
    return null;  -- nothing a member would see changed (e.g. a deleted user's id cleared)
  end if;
  perform public.write_activity(
    new.group_id,
    case when tg_op = 'INSERT' then new.created_by_member_id else public.my_seat(new.group_id) end,
    act, snap, p_settlement => new.id);
  return null;
end;
$$;

create trigger settlements_log
  after insert or update on public.settlements
  for each row execute function public.log_settlement();

-- Groups: renames and the simplify toggle.
create function public.log_group() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.name is distinct from old.name then
    perform public.write_activity(new.id, public.my_seat(new.id), 'group_renamed',
      jsonb_build_object('from', old.name, 'to', new.name));
  end if;
  if new.simplify_debts is distinct from old.simplify_debts then
    perform public.write_activity(new.id, public.my_seat(new.id),
      case when new.simplify_debts then 'simplify_on' else 'simplify_off' end, '{}'::jsonb);
  end if;
  return null;
end;
$$;

create trigger groups_log
  after update on public.groups
  for each row execute function public.log_group();

-- Seats: a guest (no login) is always a plain member, and a seat that loses its login is marked
-- as left. BEFORE triggers also run for the foreign key that clears user_id when an account is
-- deleted, so that path is covered too.
create function public.seat_rules() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if new.user_id is null then
    new.role := 'member';
    new.claimed_at := null;
    if tg_op = 'UPDATE' and old.user_id is not null then
      new.left_at := now();
    end if;
  else
    new.left_at := null;
  end if;
  return new;
end;
$$;

create trigger group_members_seat_rules
  before insert or update on public.group_members
  for each row execute function public.seat_rules();

-- When a seat loses its login by any path (leaving and removal do this themselves first, with the
-- caller's local date; account deletion doesn't), its repeats stop and its person's links stop.
create function public.seat_lost_login() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if old.user_id is not null and new.user_id is null then
    perform public.stop_repeats_for_seat(new.id, 'member_left', null);
    perform public.revoke_links_by(new.group_id, old.user_id);
  end if;
  return null;
end;
$$;

create trigger group_members_lost_login
  after update of user_id on public.group_members
  for each row execute function public.seat_lost_login();

-- Deletes a group and everything in it, children first. A plain `delete from groups` can't:
-- Postgres checks the cascade to seats before the cascade to shares and expenses that point at
-- those seats, and refuses. Only delete_group and check_group_owners call this.
create function public.purge_group(gid uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  set constraints public.group_members_check_owners, public.expenses_check_and_log,
    public.expense_shares_check_and_log deferred;
  delete from public.expense_shares where group_id = gid;
  delete from public.expenses where group_id = gid;  -- personal links clear (on delete set null)
  delete from public.recurring_expense_shares where group_id = gid;
  delete from public.recurring_expenses where group_id = gid;
  delete from public.settlements where group_id = gid;
  delete from public.group_invites where group_id = gid;
  delete from public.group_members where group_id = gid;
  delete from public.groups where id = gid;  -- history goes with it
end;
$$;

-- A group with anyone signed in always has a signed-in owner, and a group nobody can sign in to
-- any more (its last person deleted their account) is deleted rather than left behind with
-- everyone's names in it. API paths can't break this (the functions refuse first, and this
-- raises); with no login (account deletion) it repairs instead of failing.
create function public.check_group_owners() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  gid uuid;
  first_login uuid;
begin
  if tg_op = 'DELETE' then gid := old.group_id; else gid := new.group_id; end if;
  if not exists (select 1 from public.groups g where g.id = gid) then
    return null;
  end if;
  if not exists (select 1 from public.group_members m
                 where m.group_id = gid and m.user_id is not null) then
    if (select auth.uid()) is null then
      perform public.purge_group(gid);
      return null;
    end if;
    raise exception 'a group needs at least one person in it' using errcode = 'SP409';
  end if;
  if not exists (select 1 from public.group_members m
                 where m.group_id = gid and m.user_id is not null and m.role = 'owner') then
    if (select auth.uid()) is null then
      select m.id into first_login from public.group_members m
      where m.group_id = gid and m.user_id is not null order by m.position limit 1;
      update public.group_members set role = 'owner' where id = first_login;
      return null;
    end if;
    raise exception 'make someone else an owner first' using errcode = 'SP409';
  end if;
  return null;
end;
$$;

create constraint trigger group_members_check_owners
  after insert or update of user_id, role or delete on public.group_members
  deferrable initially deferred
  for each row execute function public.check_group_owners();

-- Seats: created, guests added, joins, leaves, removals, renames, role changes, deletions.
create function public.log_member() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  actor uuid;
begin
  if tg_op = 'INSERT' then
    if new.user_id is not null then
      perform public.write_activity(new.group_id, new.id,
        case when exists (select 1 from public.group_members m
                          where m.group_id = new.group_id and m.id <> new.id)
             then 'member_joined' else 'group_created' end,
        jsonb_build_object('display_name', new.display_name), p_member => new.id);
    else
      perform public.write_activity(new.group_id, public.my_seat(new.group_id), 'member_added',
        jsonb_build_object('display_name', new.display_name), p_member => new.id);
    end if;
    return null;
  end if;

  if tg_op = 'DELETE' then
    perform public.write_activity(old.group_id, public.my_seat(old.group_id), 'member_deleted',
      jsonb_build_object('display_name', old.display_name), p_member => old.id);
    return null;
  end if;

  -- Someone leaving has no seat once the update lands, so name their old one.
  actor := case when old.user_id is not null and old.user_id = (select auth.uid())
                then old.id else public.my_seat(new.group_id) end;
  if old.user_id is null and new.user_id is not null then
    perform public.write_activity(new.group_id, new.id, 'member_joined',
      jsonb_build_object('display_name', new.display_name), p_member => new.id);
  elsif old.user_id is not null and new.user_id is null then
    perform public.write_activity(new.group_id, actor,
      case when actor is null or actor = old.id then 'member_left' else 'member_removed' end,
      jsonb_build_object('display_name', new.display_name), p_member => new.id);
  end if;
  if new.display_name is distinct from old.display_name then
    perform public.write_activity(new.group_id, actor, 'member_renamed',
      jsonb_build_object('from', old.display_name, 'to', new.display_name), p_member => new.id);
  end if;
  if new.role is distinct from old.role and new.user_id is not null then
    perform public.write_activity(new.group_id, actor, 'member_role',
      jsonb_build_object('from', old.role, 'to', new.role), p_member => new.id);
  end if;
  return null;
end;
$$;

create trigger group_members_log
  after insert or update or delete on public.group_members
  for each row execute function public.log_member();

revoke execute on function public.check_and_log_expense() from public, anon, authenticated, service_role;
revoke execute on function public.check_and_log_recurring() from public, anon, authenticated, service_role;
revoke execute on function public.stamp_creator_seat() from public, anon, authenticated, service_role;
revoke execute on function public.soft_delete_is_final() from public, anon, authenticated, service_role;
revoke execute on function public.log_settlement() from public, anon, authenticated, service_role;
revoke execute on function public.log_group() from public, anon, authenticated, service_role;
revoke execute on function public.seat_rules() from public, anon, authenticated, service_role;
revoke execute on function public.seat_lost_login() from public, anon, authenticated, service_role;
revoke execute on function public.check_group_owners() from public, anon, authenticated, service_role;
revoke execute on function public.purge_group(uuid) from public, anon, authenticated, service_role;
revoke execute on function public.log_member() from public, anon, authenticated, service_role;

-- ---- Functions the API calls as the user --------------------------------------------------------

-- A new group with the caller as its first owner. At most 50 groups per person.
create function public.create_group(p_name text, p_kind text, p_my_name text) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  gid uuid;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  -- One person's group creations run one at a time, so the cap holds.
  perform pg_advisory_xact_lock(hashtextextended('create_group:' || uid::text, 0));
  if (select count(*) from public.group_members m where m.user_id = uid) >= 50 then
    raise exception 'you are in the most groups allowed' using errcode = 'SP409';
  end if;
  insert into public.groups (created_by, name, kind) values (uid, p_name, p_kind)
  returning id into gid;
  insert into public.group_members (group_id, user_id, display_name, position, role, claimed_at)
  values (gid, uid, p_my_name, 0, 'owner', now());
  return gid;
end;
$$;

-- An owner adds someone by name (a guest seat). At most 50 seats in a group.
create function public.add_guest(gid uuid, p_name text) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  seat uuid;
  next_position integer;
begin
  perform 1 from public.groups g where g.id = gid for no key update;
  if (select auth.uid()) is null or not found or not public.is_group_owner(gid) then
    raise exception 'no such group' using errcode = 'SP404';
  end if;
  if (select count(*) from public.group_members m where m.group_id = gid) >= 50 then
    raise exception 'this group has the most people allowed' using errcode = 'SP409';
  end if;
  select coalesce(max(m.position), -1) + 1 into next_position
  from public.group_members m where m.group_id = gid;
  insert into public.group_members (group_id, display_name, position)
  values (gid, p_name, next_position)
  returning id into seat;
  return seat;
end;
$$;

-- The person in a seat renames it (owners can rename any seat directly).
create function public.rename_my_seat(gid uuid, p_name text) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  seat uuid := public.my_seat(gid);
begin
  if (select auth.uid()) is null or seat is null then
    raise exception 'not in this group' using errcode = 'SP404';
  end if;
  update public.group_members set display_name = p_name where id = seat;
end;
$$;

-- An owner makes an invite link for a guest seat. Any earlier unused link for that seat stops
-- working (expired ones included, so making a new link always works).
create function public.issue_invite(p_member uuid, p_token_hash bytea) returns timestamptz
language plpgsql
security definer
set search_path = ''
as $$
declare
  seat public.group_members;
  expires timestamptz;
begin
  select * into seat from public.group_members m where m.id = p_member;
  if (select auth.uid()) is null or not found then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  perform 1 from public.groups g where g.id = seat.group_id for no key update;
  select * into seat from public.group_members m where m.id = p_member for no key update;
  if not found or not public.is_group_owner(seat.group_id) then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  if seat.user_id is not null then
    raise exception 'this person has already joined' using errcode = 'SP409';
  end if;
  update public.group_invites set revoked_at = now()
  where member_id = p_member and used_at is null and revoked_at is null;
  insert into public.group_invites (group_id, created_by, member_id, token_hash)
  values (seat.group_id, (select auth.uid()), p_member, p_token_hash)
  returning expires_at into expires;
  return expires;
end;
$$;

-- An owner stops a seat's open invite link.
create function public.revoke_invite(p_member uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  gid uuid;
begin
  select m.group_id into gid from public.group_members m where m.id = p_member;
  if (select auth.uid()) is null or gid is null or not public.is_group_owner(gid) then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  update public.group_invites set revoked_at = now()
  where member_id = p_member and used_at is null and revoked_at is null;
end;
$$;

-- A link works only while whoever made it is still an owner of the group: removing someone, or
-- them leaving or stepping down, stops every link they made.
create function public.invite_from_owner(p_invite uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.group_invites i
    join public.group_members m on m.group_id = i.group_id and m.user_id = i.created_by
    where i.id = p_invite and m.role = 'owner'
  );
$$;

revoke execute on function public.invite_from_owner(uuid) from public, anon, authenticated, service_role;

-- What someone holding a live link may see before joining: names only, nothing with money.
create function public.invite_preview(p_token_hash bytea)
returns table (group_id uuid, group_name text, seat_name text, inviter_name text,
               member_count integer, expires_at timestamptz, state text)
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  inv public.group_invites;
begin
  if (select auth.uid()) is null or p_token_hash is null then
    return;
  end if;
  select * into inv from public.group_invites i where i.token_hash = p_token_hash;
  if not found then
    return;
  end if;
  if public.is_group_member(inv.group_id) then
    state := 'member';
    group_id := inv.group_id;  -- they can open it already
  elsif inv.revoked_at is not null or inv.used_at is not null or inv.expires_at <= now()
     or not public.invite_from_owner(inv.id) then
    state := 'gone';
    return next;  -- no names for a dead link
    return;
  else
    state := 'ok';
  end if;
  select g.name into group_name from public.groups g where g.id = inv.group_id;
  select m.display_name into seat_name from public.group_members m where m.id = inv.member_id;
  select m.display_name into inviter_name from public.group_members m
    where m.group_id = inv.group_id and m.user_id = inv.created_by;
  select count(*)::integer into member_count from public.group_members m
    where m.group_id = inv.group_id;
  expires_at := inv.expires_at;
  return next;
end;
$$;

-- Joins the caller to the seat the link is for: once, by someone not already in the group.
create function public.claim_invite(p_token_hash bytea) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  inv public.group_invites;
  seat public.group_members;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  select * into inv from public.group_invites i where i.token_hash = p_token_hash;
  if not found then
    raise exception 'no such invite' using errcode = 'SP404';
  end if;
  -- Group, then seat, then invite: the order every membership change takes.
  perform 1 from public.groups g where g.id = inv.group_id for no key update;
  if not found then
    raise exception 'no such invite' using errcode = 'SP404';
  end if;
  select * into seat from public.group_members m where m.id = inv.member_id for no key update;
  select * into inv from public.group_invites i where i.id = inv.id for update;
  if public.is_group_member(inv.group_id) then
    raise exception 'already in this group' using errcode = 'SP409';
  end if;
  if inv.revoked_at is not null or inv.used_at is not null or inv.expires_at <= now()
     or seat.id is null or seat.user_id is not null or not public.invite_from_owner(inv.id) then
    raise exception 'this invite no longer works' using errcode = 'SP410';
  end if;
  if (select count(*) from public.group_members m where m.user_id = uid) >= 50 then
    raise exception 'you are in the most groups allowed' using errcode = 'SP409';
  end if;
  update public.group_members set user_id = uid, claimed_at = now() where id = seat.id;
  update public.group_invites set used_at = now(), used_by = uid where id = inv.id;
  return inv.group_id;
end;
$$;

-- Stops every repeat a seat pays for or shares in when its person leaves, is removed or deletes
-- their account, with a history row saying why. Dates from p_day on no longer post (p_day is the
-- caller's local date from the API, kept within a day of UTC's).
create function public.stop_repeats_for_seat(p_seat uuid, p_reason text, p_day date)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  r record;
  seat_name text;
  day date := least(greatest(coalesce(p_day, current_date), current_date - 1), current_date + 1);
begin
  select m.display_name into seat_name from public.group_members m where m.id = p_seat;
  for r in
    select x.id, x.group_id, x.description from public.recurring_expenses x
    where x.ended_at is null
      and (x.payer_member_id = p_seat
           or exists (select 1 from public.recurring_expense_shares s
                      where s.recurring_id = x.id and s.member_id = p_seat))
    order by x.id
    for no key update
  loop
    update public.recurring_expenses set ended_at = now(), ended_on = day where id = r.id;
    perform public.write_activity(r.group_id, null, 'repeat_stopped',
      jsonb_build_object('description', r.description, 'reason', p_reason,
                         'member_id', p_seat, 'display_name', seat_name),
      p_recurring => r.id, p_member => p_seat);
  end loop;
end;
$$;

revoke execute on function public.stop_repeats_for_seat(uuid, text, date) from public, anon, authenticated, service_role;

-- Stops every open link a person made in a group (when they stop being an owner there), so a
-- link never comes back to life if they're made owner again later.
create function public.revoke_links_by(gid uuid, maker uuid) returns void
language sql
security definer
set search_path = ''
as $$
  update public.group_invites set revoked_at = now()
  where group_id = gid and created_by = maker and used_at is null and revoked_at is null;
$$;

revoke execute on function public.revoke_links_by(uuid, uuid) from public, anon, authenticated, service_role;

-- Leaving: the caller's seat becomes a guest again with the same name, so balances still add up.
-- Links from the caller's own transactions to this group's expenses are cleared (they can't see
-- those shares any more, so their spending counts those purchases in full; D-018).
create function public.leave_group(gid uuid, p_today date default null) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  seat public.group_members;
begin
  perform 1 from public.groups g where g.id = gid for no key update;
  select * into seat from public.group_members m
  where m.group_id = gid and m.user_id = uid
  for no key update;
  if uid is null or not found then
    raise exception 'not in this group' using errcode = 'SP404';
  end if;
  if not exists (select 1 from public.group_members m
                 where m.group_id = gid and m.user_id is not null and m.user_id <> uid) then
    raise exception 'you are the last person in this group: delete it instead'
      using errcode = 'SP409';
  end if;
  if seat.role = 'owner' and not exists (
    select 1 from public.group_members m
    where m.group_id = gid and m.role = 'owner' and m.user_id is not null and m.user_id <> uid
  ) then
    raise exception 'make someone else an owner first' using errcode = 'SP409';
  end if;
  update public.transactions t set expense_id = null
  where t.user_id = uid
    and t.expense_id in (select e.id from public.expenses e where e.group_id = gid);
  -- Repeats this seat is part of stop (nobody keeps being charged or credited after leaving), and
  -- links they made stop working.
  perform public.stop_repeats_for_seat(seat.id, 'member_left', p_today);
  perform public.revoke_links_by(gid, uid);
  update public.group_members set user_id = null where id = seat.id;
end;
$$;

-- An owner turns another member's seat back into a guest.
create function public.remove_member(p_member uuid, p_today date default null) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  seat public.group_members;
begin
  select * into seat from public.group_members m where m.id = p_member;
  if uid is null or not found then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  perform 1 from public.groups g where g.id = seat.group_id for no key update;
  select * into seat from public.group_members m where m.id = p_member for no key update;
  if not found or not public.is_group_owner(seat.group_id) then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  if seat.user_id = uid then
    raise exception 'use leave to remove yourself' using errcode = 'SP409';
  end if;
  if seat.user_id is null then
    raise exception 'this person is already a guest' using errcode = 'SP409';
  end if;
  update public.transactions t set expense_id = null
  where t.user_id = seat.user_id
    and t.expense_id in (select e.id from public.expenses e where e.group_id = seat.group_id);
  perform public.stop_repeats_for_seat(seat.id, 'member_removed', p_today);
  perform public.revoke_links_by(seat.group_id, seat.user_id);
  update public.group_members set user_id = null where id = seat.id;
end;
$$;

-- The other person in a settlement says it didn't happen. Disputed payments don't count in
-- balances until the dispute is withdrawn or the payment is deleted (D-018).
create function public.dispute_settlement(p_settlement uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  s public.settlements;
  mine uuid;
begin
  select * into s from public.settlements x where x.id = p_settlement for update;
  if uid is null or not found or not public.is_group_member(s.group_id)
     or s.deleted_at is not null then
    raise exception 'no such payment' using errcode = 'SP404';
  end if;
  mine := public.my_seat(s.group_id);
  if mine is null or (mine is distinct from s.from_member_id
                      and mine is distinct from s.to_member_id) then
    raise exception 'only the two people in a payment can dispute it' using errcode = 'SP403';
  end if;
  if s.created_by_member_id is not distinct from mine or s.created_by = uid then
    raise exception 'you recorded this payment: delete it instead' using errcode = 'SP403';
  end if;
  if s.status = 'disputed' then
    return;
  end if;
  update public.settlements
  set status = 'disputed', disputed_by_member_id = mine, disputed_at = now()
  where id = s.id;
end;
$$;

create function public.withdraw_dispute(p_settlement uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  s public.settlements;
  mine uuid;
begin
  select * into s from public.settlements x where x.id = p_settlement for update;
  if uid is null or not found or not public.is_group_member(s.group_id)
     or s.deleted_at is not null then
    raise exception 'no such payment' using errcode = 'SP404';
  end if;
  if s.status <> 'disputed' then
    return;
  end if;
  mine := public.my_seat(s.group_id);
  if mine is null or s.disputed_by_member_id is distinct from mine then
    raise exception 'only the person who disputed it can withdraw that' using errcode = 'SP403';
  end if;
  update public.settlements
  set status = 'recorded', disputed_by_member_id = null, disputed_at = null
  where id = s.id;
end;
$$;

-- Posts one date of a repeat. The API works out which dates are due (money.schedule) and posts
-- them oldest first; this checks the date (is_repeat_date, up to tomorrow in UTC, after the last
-- posted date, not after the repeat stopped), copies the stored split, and posts each date once.
-- A refused date is an answer, not an error, so a page that posts due dates never fails.
create function public.post_recurring_expense(p_recurring uuid, p_on date) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  r public.recurring_expenses;
  new_id uuid;
begin
  if (select auth.uid()) is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  -- Group first, then the repeat: the order delete_group and every membership change take.
  select * into r from public.recurring_expenses x where x.id = p_recurring;
  if not found or not public.is_group_member(r.group_id) then
    raise exception 'no such repeat' using errcode = 'SP404';
  end if;
  perform 1 from public.groups g where g.id = r.group_id for key share;
  select * into r from public.recurring_expenses x where x.id = p_recurring for no key update;
  if not found then
    raise exception 'no such repeat' using errcode = 'SP404';
  end if;
  if p_on is null or p_on > current_date + 1
     or (r.last_posted_on is not null and p_on <= r.last_posted_on)
     or (r.ended_on is not null and p_on >= r.ended_on) then
    return 'not_due';
  end if;
  if not public.is_repeat_date(r.freq, r.anchor_date, p_on) then
    return 'not_a_date';
  end if;
  -- The expense and its shares are written in two statements; check them together at commit
  -- even if the caller switched checks to immediate.
  set constraints public.expenses_check_and_log, public.expense_shares_check_and_log deferred;

  insert into public.expenses
    (group_id, created_by, payer_member_id, description, total_minor, currency, split_method,
     occurred_on, recurring_id)
  values
    (r.group_id, r.created_by, r.payer_member_id, r.description, r.total_minor, r.currency,
     r.split_method, p_on, r.id)
  on conflict (recurring_id, occurred_on) where recurring_id is not null do nothing
  returning id into new_id;

  if new_id is not null then
    insert into public.expense_shares (group_id, expense_id, member_id, amount_minor, weight)
    select r.group_id, new_id, s.member_id, s.amount_minor, s.weight
    from public.recurring_expense_shares s where s.recurring_id = r.id;
  end if;
  update public.recurring_expenses set last_posted_on = greatest(last_posted_on, p_on)
  where id = r.id;
  return case when new_id is null then 'already' else 'posted' end;
end;
$$;

-- Whoever added a repeat, or an owner, stops it. Stopping is final. p_today is the stopper's own
-- local date (the API's); dates from it on no longer post. It must be within a day of UTC's.
create function public.stop_repeat(p_recurring uuid, p_today date) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  r public.recurring_expenses;
begin
  select * into r from public.recurring_expenses x where x.id = p_recurring for no key update;
  if uid is null or not found or not public.is_group_member(r.group_id) then
    raise exception 'no such repeat' using errcode = 'SP404';
  end if;
  if r.created_by is distinct from uid and not public.is_group_owner(r.group_id) then
    raise exception 'only whoever added it or an owner can stop it' using errcode = 'SP403';
  end if;
  if r.ended_at is not null then
    return;
  end if;
  update public.recurring_expenses
  set ended_at = now(),
      ended_on = least(greatest(coalesce(p_today, current_date), current_date - 1), current_date + 1)
  where id = r.id;
  perform public.write_activity(r.group_id, public.my_seat(r.group_id), 'repeat_stopped',
    jsonb_build_object('description', r.description), p_recurring => r.id);
end;
$$;

-- An owner deletes a group, only when nobody else with a login is in it (deleting takes everyone's
-- history with it).
create function public.delete_group(gid uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform 1 from public.groups g where g.id = gid for update;
  if (select auth.uid()) is null or not found or not public.is_group_owner(gid) then
    raise exception 'no such group' using errcode = 'SP404';
  end if;
  if public.group_has_other_logins(gid) then
    raise exception 'someone else is still in this group' using errcode = 'SP409';
  end if;
  perform public.purge_group(gid);
end;
$$;

-- An owner makes someone who has joined an owner, or a plain member again. Takes the group lock
-- first like every membership change, so two owners stepping each other down at once run one
-- after the other and the second is refused: a group always keeps a signed-in owner.
create function public.set_member_role(p_member uuid, p_role text) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  seat public.group_members;
begin
  select * into seat from public.group_members m where m.id = p_member;
  if (select auth.uid()) is null or not found then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  perform 1 from public.groups g where g.id = seat.group_id for no key update;
  select * into seat from public.group_members m where m.id = p_member for no key update;
  if not found or not public.is_group_owner(seat.group_id) then
    raise exception 'no such member' using errcode = 'SP404';
  end if;
  if p_role not in ('owner', 'member') then
    raise exception 'no such role' using errcode = 'SP409';
  end if;
  if seat.user_id is null then
    raise exception 'only someone who has joined can be an owner' using errcode = 'SP409';
  end if;
  if p_role = 'member' and seat.role = 'owner' and not exists (
    select 1 from public.group_members m
    where m.group_id = seat.group_id and m.id <> seat.id and m.role = 'owner'
      and m.user_id is not null
  ) then
    raise exception 'make someone else an owner first' using errcode = 'SP409';
  end if;
  update public.group_members set role = p_role where id = seat.id;
  if p_role = 'member' then
    perform public.revoke_links_by(seat.group_id, seat.user_id);
  end if;
end;
$$;

-- Whether someone other than the caller has put this expense in their own spending (a linked
-- purchase). Answers only whoever may edit the expense (its creator or an owner), names nobody.
create function public.expense_linked_by_others(eid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.transactions t
    join public.expenses e on e.id = t.expense_id
    where t.expense_id = eid and t.user_id is distinct from (select auth.uid())
      and public.is_group_member(e.group_id)
      -- Only whoever may edit the expense gets an answer (it's one bit about someone's ledger).
      and (e.created_by = (select auth.uid()) or public.is_group_owner(e.group_id))
  );
$$;

revoke execute on function public.create_group(text, text, text) from public, anon, service_role;
revoke execute on function public.add_guest(uuid, text) from public, anon, service_role;
revoke execute on function public.rename_my_seat(uuid, text) from public, anon, service_role;
revoke execute on function public.issue_invite(uuid, bytea) from public, anon, service_role;
revoke execute on function public.revoke_invite(uuid) from public, anon, service_role;
revoke execute on function public.invite_preview(bytea) from public, anon, service_role;
revoke execute on function public.claim_invite(bytea) from public, anon, service_role;
revoke execute on function public.leave_group(uuid, date) from public, anon, service_role;
revoke execute on function public.remove_member(uuid, date) from public, anon, service_role;
revoke execute on function public.dispute_settlement(uuid) from public, anon, service_role;
revoke execute on function public.withdraw_dispute(uuid) from public, anon, service_role;
revoke execute on function public.post_recurring_expense(uuid, date) from public, anon, service_role;
revoke execute on function public.stop_repeat(uuid, date) from public, anon, service_role;
revoke execute on function public.delete_group(uuid) from public, anon, service_role;
revoke execute on function public.set_member_role(uuid, text) from public, anon, service_role;
revoke execute on function public.expense_linked_by_others(uuid) from public, anon, service_role;
grant execute on function public.create_group(text, text, text) to authenticated;
grant execute on function public.add_guest(uuid, text) to authenticated;
grant execute on function public.rename_my_seat(uuid, text) to authenticated;
grant execute on function public.issue_invite(uuid, bytea) to authenticated;
grant execute on function public.revoke_invite(uuid) to authenticated;
grant execute on function public.invite_preview(bytea) to authenticated;
grant execute on function public.claim_invite(bytea) to authenticated;
grant execute on function public.leave_group(uuid, date) to authenticated;
grant execute on function public.remove_member(uuid, date) to authenticated;
grant execute on function public.dispute_settlement(uuid) to authenticated;
grant execute on function public.withdraw_dispute(uuid) to authenticated;
grant execute on function public.post_recurring_expense(uuid, date) to authenticated;
grant execute on function public.stop_repeat(uuid, date) to authenticated;
grant execute on function public.delete_group(uuid) to authenticated;
grant execute on function public.set_member_role(uuid, text) to authenticated;
grant execute on function public.expense_linked_by_others(uuid) to authenticated;

-- ---- Privileges and policies --------------------------------------------------------------------
-- A table-level grant covers every column, so each table's broad grant is revoked before the
-- column lists are granted (otherwise the column grants would change nothing).

-- groups: created only through create_group (the group and its owner seat together) and deleted
-- only through delete_group.
revoke insert, delete on table public.groups from authenticated;
drop policy groups_delete_owner on public.groups;

-- group_members: seats are created by create_group and add_guest, claimed by claim_invite, and
-- made owner or member by set_member_role (which takes the group lock). Owners rename and reorder
-- directly; only guest seats can be deleted, and history still blocks it through foreign keys.
revoke insert, update on table public.group_members from authenticated;
grant update (display_name, position) on table public.group_members to authenticated;
alter policy group_members_delete_owner on public.group_members
  using (public.is_group_owner(group_id) and user_id is null);

-- expenses: inserts name only what the API sends. Whoever added one, or an owner, edits it or
-- deletes it softly (so an expense never freezes when its creator leaves), and a deleted expense
-- stays deleted. The currency is fixed once added (personal purchases link to it in that currency).
-- No hard deletes: the history keeps everything.
revoke insert, update, delete on table public.expenses from authenticated;
grant insert (group_id, payer_member_id, description, total_minor, currency, split_method,
              occurred_on)
  on table public.expenses to authenticated;
grant update (payer_member_id, description, total_minor, split_method, occurred_on, deleted_at)
  on table public.expenses to authenticated;
alter policy expenses_update_creator on public.expenses
  using (
    public.is_group_member(group_id) and deleted_at is null
    and (created_by = (select auth.uid()) or public.is_group_owner(group_id))
  )
  with check (public.is_group_member(group_id));
drop policy expenses_delete_creator on public.expenses;

-- expense_shares: replaced (deleted and inserted) when an expense is edited, by whoever may edit
-- the expense; never on a deleted expense.
revoke insert, update, delete on table public.expense_shares from authenticated;
grant insert (group_id, expense_id, member_id, amount_minor, weight)
  on table public.expense_shares to authenticated;
grant delete on table public.expense_shares to authenticated;
alter policy expense_shares_insert_creator on public.expense_shares
  with check (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.group_id = expense_shares.group_id and e.deleted_at is null
        and (e.created_by = (select auth.uid()) or public.is_group_owner(e.group_id))
    )
  );
alter policy expense_shares_delete_creator on public.expense_shares
  using (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.deleted_at is null
        and (e.created_by = (select auth.uid()) or public.is_group_owner(e.group_id))
    )
  );
drop policy expense_shares_update_creator on public.expense_shares;

-- settlements: recorded by one of the two people in it (or by an owner, for a payment between two
-- guests); deleted softly by whoever recorded it or an owner. Status and disputes change only
-- through dispute_settlement / withdraw_dispute.
revoke insert, update, delete on table public.settlements from authenticated;
grant insert (group_id, from_member_id, to_member_id, amount_minor, currency, method_note,
              occurred_on)
  on table public.settlements to authenticated;
grant update (deleted_at) on table public.settlements to authenticated;
alter policy settlements_insert_member on public.settlements
  with check (
    public.is_group_member(group_id) and created_by = (select auth.uid())
    and (
      exists (
        select 1 from public.group_members m
        where m.group_id = settlements.group_id
          and m.id in (from_member_id, to_member_id) and m.user_id = (select auth.uid())
      )
      or (
        public.is_group_owner(group_id)
        and not exists (
          select 1 from public.group_members m
          where m.group_id = settlements.group_id
            and m.id in (from_member_id, to_member_id) and m.user_id is not null
        )
      )
    )
  );
alter policy settlements_update_creator on public.settlements
  using (
    public.is_group_member(group_id) and deleted_at is null
    and (created_by = (select auth.uid()) or public.is_group_owner(group_id))
  )
  with check (public.is_group_member(group_id));
drop policy settlements_delete_creator on public.settlements;

-- transactions: a personal purchase links to at most one shared expense, in its own currency,
-- and an expense can't be linked twice by the same person (a refund is its own expense, D-014).
create unique index transactions_one_link_per_expense
  on public.transactions (user_id, expense_id) where expense_id is not null;
alter policy transactions_insert_own on public.transactions
  with check (
    (select auth.uid()) = user_id
    and (expense_id is null or exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.currency = transactions.currency and e.deleted_at is null
    ))
  );
alter policy transactions_update_own on public.transactions
  using ((select auth.uid()) = user_id)
  with check (
    (select auth.uid()) = user_id
    and (expense_id is null or exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.currency = transactions.currency
    ))
  );

-- recurring_expenses: members read and add; stopping goes through stop_repeat.
alter table public.recurring_expenses enable row level security;
alter table public.recurring_expenses force row level security;
revoke all on table public.recurring_expenses from anon, authenticated, service_role;
grant select on table public.recurring_expenses to authenticated;
grant insert (group_id, payer_member_id, description, total_minor, currency, split_method, freq,
              anchor_date)
  on table public.recurring_expenses to authenticated;
create policy recurring_expenses_select_member on public.recurring_expenses
  for select to authenticated using (public.is_group_member(group_id));
create policy recurring_expenses_insert_member on public.recurring_expenses
  for insert to authenticated
  with check (public.is_group_member(group_id) and created_by = (select auth.uid()));

-- recurring_expense_shares: written once, with the repeat, by whoever added it.
alter table public.recurring_expense_shares enable row level security;
alter table public.recurring_expense_shares force row level security;
revoke all on table public.recurring_expense_shares from anon, authenticated, service_role;
grant select on table public.recurring_expense_shares to authenticated;
grant insert (group_id, recurring_id, member_id, amount_minor, weight)
  on table public.recurring_expense_shares to authenticated;
create policy recurring_expense_shares_select_member on public.recurring_expense_shares
  for select to authenticated using (public.is_group_member(group_id));
create policy recurring_expense_shares_insert_creator on public.recurring_expense_shares
  for insert to authenticated
  with check (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.recurring_expenses r
      where r.id = recurring_id and r.group_id = recurring_expense_shares.group_id
        and r.created_by = (select auth.uid()) and r.ended_at is null
        and r.last_posted_on is null
    )
  );

-- group_invites: owners see which seats have an open link (never the hash). All writes go
-- through issue_invite / revoke_invite / claim_invite.
alter table public.group_invites enable row level security;
alter table public.group_invites force row level security;
revoke all on table public.group_invites from anon, authenticated, service_role;
grant select (id, group_id, created_at, member_id, expires_at, used_at, revoked_at)
  on table public.group_invites to authenticated;
create policy group_invites_select_owner on public.group_invites
  for select to authenticated using (public.is_group_owner(group_id));

-- group_activity: members read their group's history. No one writes it but the triggers.
alter table public.group_activity enable row level security;
alter table public.group_activity force row level security;
revoke all on table public.group_activity from anon, authenticated, service_role;
grant select on table public.group_activity to authenticated;
create policy group_activity_select_member on public.group_activity
  for select to authenticated using (public.is_group_member(group_id));

-- ---- Existing data ------------------------------------------------------------------------------
-- Every expense already stored must pass the new check, and gets a first history row, so its first
-- edit shows what changed (hosted databases have none yet; local demo data does).
do $$
begin
  if exists (
    select 1 from public.expenses e
    where not exists (select 1 from public.expense_shares s where s.expense_id = e.id)
       or e.total_minor <> (select coalesce(sum(s.amount_minor), 0)
                            from public.expense_shares s where s.expense_id = e.id)
  ) then
    raise exception 'an existing shared expense has shares that do not add up to its total';
  end if;
end
$$;

insert into public.group_activity (group_id, actor_member_id, action, expense_id, snapshot)
select e.group_id, null, 'expense_added', e.id, public.expense_snapshot(e.id)
from public.expenses e
order by e.created_at, e.id;
