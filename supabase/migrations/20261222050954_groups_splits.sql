-- Groups, members, shared expenses, shares and settlements (SPEC §6, §7.2).
--
-- Rule 6: group members see that group's shared expenses and nothing else. Group-owned rows
-- carry group_id and are readable only through public.is_group_member(group_id). Members are
-- identified by group_members.id, so guests (no login yet, user_id null) can hold shares and
-- settlements before they claim their spot (claiming arrives in M4).
-- position gives a stable member order for split tie-breaks (SPEC §7.2).
-- Composite foreign keys (x_id, group_id) keep every share, payer and settlement inside one group.
-- Deleting a user sets user_id/created_by to null so other members' balances still add up.

create table public.groups (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  name text not null check (length(name) between 1 and 80),
  kind text not null default 'other'
    check (kind in ('roommates', 'couple', 'family', 'trip', 'event', 'other')),
  simplify_debts boolean not null default false
);

create table public.group_members (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  user_id uuid references auth.users (id) on delete set null,
  display_name text not null check (length(display_name) between 1 and 60),
  position integer not null check (position >= 0),
  role text not null default 'member' check (role in ('owner', 'member')),
  claimed_at timestamptz,
  unique (group_id, position),
  unique (id, group_id)
);

create unique index group_members_one_seat_per_user
  on public.group_members (group_id, user_id) where user_id is not null;
create index group_members_user_idx on public.group_members (user_id) where user_id is not null;

create table public.expenses (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  payer_member_id uuid not null,
  description text not null check (length(description) between 1 and 120),
  total_minor bigint not null check (total_minor <> 0),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  split_method text not null check (split_method in ('equal', 'exact', 'percent', 'shares')),
  occurred_on date not null,
  deleted_at timestamptz,
  unique (id, group_id),
  foreign key (payer_member_id, group_id) references public.group_members (id, group_id)
);

create index expenses_group_idx on public.expenses (group_id, occurred_on desc);

create trigger expenses_set_updated_at before update on public.expenses
  for each row execute function public.set_updated_at();

create table public.expense_shares (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null,
  created_at timestamptz not null default now(),
  expense_id uuid not null,
  member_id uuid not null,
  amount_minor bigint not null,
  -- The input for percent (basis points) or shares splits; null for equal and exact.
  weight integer check (weight > 0),
  unique (expense_id, member_id),
  foreign key (expense_id, group_id) references public.expenses (id, group_id) on delete cascade,
  foreign key (member_id, group_id) references public.group_members (id, group_id)
);

create table public.settlements (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  created_at timestamptz not null default now(),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  from_member_id uuid not null,
  to_member_id uuid not null,
  amount_minor bigint not null check (amount_minor > 0),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  method_note text check (length(method_note) <= 120),
  occurred_on date not null,
  status text not null default 'recorded' check (status in ('recorded', 'disputed')),
  disputed_by_member_id uuid,
  disputed_at timestamptz,
  check (from_member_id <> to_member_id),
  foreign key (from_member_id, group_id) references public.group_members (id, group_id),
  foreign key (to_member_id, group_id) references public.group_members (id, group_id),
  foreign key (disputed_by_member_id, group_id) references public.group_members (id, group_id)
);

create index settlements_group_idx on public.settlements (group_id, occurred_on desc);

-- A transaction can point at the shared expense it paid for.
alter table public.transactions
  add constraint transactions_expense_fk
  foreign key (expense_id) references public.expenses (id) on delete set null;

-- Membership checks. SECURITY DEFINER so policies on group_members don't recurse into themselves;
-- they only ever answer about the calling user.
create function public.is_group_member(gid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.group_members m
    where m.group_id = gid and m.user_id = (select auth.uid())
  );
$$;

create function public.is_group_owner(gid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.group_members m
    where m.group_id = gid and m.user_id = (select auth.uid()) and m.role = 'owner'
  );
$$;

-- Whether a group has any members yet. Needs no access to the groups row, so it also works while
-- that row is being inserted (INSERT ... RETURNING checks the select policy).
create function public.group_has_members(gid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (select 1 from public.group_members m where m.group_id = gid);
$$;

-- True only for the creator of a group that has no members yet, so they can add themselves as
-- its first owner.
create function public.can_bootstrap_group(gid uuid) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.groups g
    where g.id = gid and g.created_by = (select auth.uid())
      and not exists (select 1 from public.group_members m where m.group_id = gid)
  );
$$;

revoke execute on function public.is_group_member(uuid) from public, anon, service_role;
revoke execute on function public.is_group_owner(uuid) from public, anon, service_role;
revoke execute on function public.group_has_members(uuid) from public, anon, service_role;
revoke execute on function public.can_bootstrap_group(uuid) from public, anon, service_role;
grant execute on function public.is_group_member(uuid) to authenticated;
grant execute on function public.is_group_owner(uuid) to authenticated;
grant execute on function public.group_has_members(uuid) to authenticated;
grant execute on function public.can_bootstrap_group(uuid) to authenticated;

-- A transaction may point only at an expense the caller can see (a group they belong to).
-- The foreign key alone would accept any expense id: FK checks ignore row-level security.
alter policy transactions_insert_own on public.transactions
  with check (
    (select auth.uid()) = user_id
    and (expense_id is null or exists (select 1 from public.expenses e where e.id = expense_id))
  );
alter policy transactions_update_own on public.transactions
  using ((select auth.uid()) = user_id)
  with check (
    (select auth.uid()) = user_id
    and (expense_id is null or exists (select 1 from public.expenses e where e.id = expense_id))
  );

-- groups: created_by can't be changed (only name, kind and simplify_debts are updatable), and the
-- creator sees the group through created_by only until its first member exists.
alter table public.groups enable row level security;
alter table public.groups force row level security;
revoke all on table public.groups from anon, authenticated, service_role;
grant select, insert, delete on table public.groups to authenticated;
grant update (name, kind, simplify_debts) on table public.groups to authenticated;
create policy groups_select_member on public.groups for select to authenticated
  using (
    public.is_group_member(id)
    or (created_by = (select auth.uid()) and not public.group_has_members(id))
  );
create policy groups_insert_self on public.groups for insert to authenticated
  with check (created_by = (select auth.uid()));
create policy groups_update_owner on public.groups for update to authenticated
  using (public.is_group_owner(id)) with check (public.is_group_owner(id));
create policy groups_delete_owner on public.groups for delete to authenticated
  using (public.is_group_owner(id));

-- group_members: owners add guests (user_id null) only. Nobody can set or change user_id through
-- the API: a real person joins by claiming a guest seat with an invite (a SECURITY DEFINER
-- function in M4), never because an owner typed in their id.
alter table public.group_members enable row level security;
alter table public.group_members force row level security;
revoke all on table public.group_members from anon, authenticated, service_role;
grant select, insert, delete on table public.group_members to authenticated;
grant update (display_name, position, role) on table public.group_members to authenticated;
create policy group_members_select_member on public.group_members for select to authenticated
  using (public.is_group_member(group_id));
create policy group_members_insert_owner on public.group_members for insert to authenticated
  with check (
    (public.is_group_owner(group_id) and user_id is null)
    or (
      user_id = (select auth.uid()) and role = 'owner'
      and public.can_bootstrap_group(group_id)
    )
  );
create policy group_members_update_owner on public.group_members for update to authenticated
  using (public.is_group_owner(group_id)) with check (public.is_group_owner(group_id));
create policy group_members_delete_owner on public.group_members for delete to authenticated
  using (public.is_group_owner(group_id));

-- expenses: any member can read and add; only the person who added one can change it.
alter table public.expenses enable row level security;
alter table public.expenses force row level security;
revoke all on table public.expenses from anon, authenticated, service_role;
grant select, insert, update, delete on table public.expenses to authenticated;
create policy expenses_select_member on public.expenses for select to authenticated
  using (public.is_group_member(group_id));
create policy expenses_insert_member on public.expenses for insert to authenticated
  with check (public.is_group_member(group_id) and created_by = (select auth.uid()));
create policy expenses_update_creator on public.expenses for update to authenticated
  using (public.is_group_member(group_id) and created_by = (select auth.uid()))
  with check (public.is_group_member(group_id) and created_by = (select auth.uid()));
create policy expenses_delete_creator on public.expenses for delete to authenticated
  using (public.is_group_member(group_id) and created_by = (select auth.uid()));

-- expense_shares: readable by members; written only by whoever created the expense.
alter table public.expense_shares enable row level security;
alter table public.expense_shares force row level security;
revoke all on table public.expense_shares from anon, authenticated, service_role;
grant select, insert, update, delete on table public.expense_shares to authenticated;
create policy expense_shares_select_member on public.expense_shares for select to authenticated
  using (public.is_group_member(group_id));
create policy expense_shares_insert_creator on public.expense_shares for insert to authenticated
  with check (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.created_by = (select auth.uid())
    )
  );
create policy expense_shares_update_creator on public.expense_shares for update to authenticated
  using (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.created_by = (select auth.uid())
    )
  )
  with check (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.created_by = (select auth.uid())
    )
  );
create policy expense_shares_delete_creator on public.expense_shares for delete to authenticated
  using (
    public.is_group_member(group_id)
    and exists (
      select 1 from public.expenses e
      where e.id = expense_id and e.created_by = (select auth.uid())
    )
  );

-- settlements: readable by members; changed only by whoever recorded it. Disputes by the other
-- person go through an API function in M4.
alter table public.settlements enable row level security;
alter table public.settlements force row level security;
revoke all on table public.settlements from anon, authenticated, service_role;
grant select, insert, update, delete on table public.settlements to authenticated;
create policy settlements_select_member on public.settlements for select to authenticated
  using (public.is_group_member(group_id));
create policy settlements_insert_member on public.settlements for insert to authenticated
  with check (public.is_group_member(group_id) and created_by = (select auth.uid()));
create policy settlements_update_creator on public.settlements for update to authenticated
  using (public.is_group_member(group_id) and created_by = (select auth.uid()))
  with check (public.is_group_member(group_id) and created_by = (select auth.uid()));
create policy settlements_delete_creator on public.settlements for delete to authenticated
  using (public.is_group_member(group_id) and created_by = (select auth.uid()));
