-- Bills, bill occurrences and incomes (SPEC §6, §7.3, §7.4).
--
-- A bill's amount may be unknown: it stays null and the user is asked (SPEC §2 rule 8).
-- repeat_rule is null for one-time items; its shape is validated by the money core (M1).
-- bill_occurrences records each due date's status, so "marked paid", reminders and price creep
-- can be built. Income counts on the forecast only if it is reliable:
-- pattern in ('regular', 'fixed') or confirmed = true (SPEC §7.4).

create table public.bills (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  name text not null check (length(name) between 1 and 80),
  amount_minor bigint check (amount_minor >= 0),
  amount_is_estimate boolean not null default false,
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  type text not null check (type in (
    'housing', 'utilities', 'insurance', 'card_payment', 'loan', 'childcare',
    'medical', 'education', 'subscription', 'tax', 'other'
  )),
  repeat_rule jsonb,
  next_due_on date not null,
  autopay boolean not null default false,
  -- The account the bill is paid from, and for card_payment bills the card being paid.
  account_id uuid,
  card_account_id uuid,
  archived_at timestamptz,
  unique (id, user_id),
  unique (id, user_id, currency),
  foreign key (account_id, user_id)
    references public.accounts (id, user_id) on delete set null (account_id),
  foreign key (card_account_id, user_id)
    references public.accounts (id, user_id) on delete set null (card_account_id)
);

create index bills_user_due_idx on public.bills (user_id, next_due_on);

create table public.bill_occurrences (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  bill_id uuid not null,
  due_on date not null,
  amount_minor bigint check (amount_minor >= 0),
  -- Must match the bill's currency (composite FK), so the bill's currency can't drift away.
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  status text not null default 'due' check (status in ('due', 'paid', 'skipped')),
  paid_transaction_id uuid,
  unique (bill_id, due_on),
  foreign key (bill_id, user_id, currency)
    references public.bills (id, user_id, currency) on delete cascade,
  foreign key (paid_transaction_id, user_id)
    references public.transactions (id, user_id) on delete set null (paid_transaction_id)
);

create table public.incomes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  name text not null check (length(name) between 1 and 80),
  amount_minor bigint check (amount_minor >= 0),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  pattern text not null check (pattern in ('regular', 'fixed', 'irregular', 'one_time')),
  repeat_rule jsonb,
  next_on date,
  confirmed boolean not null default false,
  account_id uuid,
  archived_at timestamptz,
  foreign key (account_id, user_id)
    references public.accounts (id, user_id) on delete set null (account_id)
);

create index incomes_user_next_idx on public.incomes (user_id, next_on);

-- Row-level security: each user sees and changes only their own rows.
alter table public.bills enable row level security;
alter table public.bills force row level security;
revoke all on table public.bills from anon, authenticated, service_role;
grant select, insert, update, delete on table public.bills to authenticated;
create policy bills_select_own on public.bills for select to authenticated
  using ((select auth.uid()) = user_id);
create policy bills_insert_own on public.bills for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy bills_update_own on public.bills for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy bills_delete_own on public.bills for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.bill_occurrences enable row level security;
alter table public.bill_occurrences force row level security;
revoke all on table public.bill_occurrences from anon, authenticated, service_role;
grant select, insert, update, delete on table public.bill_occurrences to authenticated;
create policy bill_occurrences_select_own on public.bill_occurrences for select to authenticated
  using ((select auth.uid()) = user_id);
create policy bill_occurrences_insert_own on public.bill_occurrences for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy bill_occurrences_update_own on public.bill_occurrences for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy bill_occurrences_delete_own on public.bill_occurrences for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.incomes enable row level security;
alter table public.incomes force row level security;
revoke all on table public.incomes from anon, authenticated, service_role;
grant select, insert, update, delete on table public.incomes to authenticated;
create policy incomes_select_own on public.incomes for select to authenticated
  using ((select auth.uid()) = user_id);
create policy incomes_insert_own on public.incomes for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy incomes_update_own on public.incomes for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy incomes_delete_own on public.incomes for delete to authenticated
  using ((select auth.uid()) = user_id);
