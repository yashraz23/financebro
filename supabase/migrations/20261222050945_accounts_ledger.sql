-- Accounts, balance snapshots and transactions (SPEC §6).
--
-- Money is a signed integer count of minor units in the account's currency (SPEC §2 rule 2):
-- negative = money out, positive = money in. Declined payments and payment requests are never
-- stored as transactions (SPEC §7.1), so they can't become spending.
-- Composite foreign keys (account_id, user_id[, currency]) stop a row from being attached to
-- another user's account: plain foreign-key checks ignore row-level security.

create table public.accounts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  name text not null check (length(name) between 1 and 80),
  type text not null check (type in ('checking', 'savings', 'cash', 'credit_card', 'loan')),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  -- Credit cards only. The card bill uses the closed statement (or the planned payment), never the
  -- open balance, so card spending is never counted twice (SPEC §6, §7.4; DECISIONS.md).
  statement_balance_minor bigint,
  statement_close_day smallint check (statement_close_day between 1 and 31),
  payment_due_day smallint check (payment_due_day between 1 and 31),
  planned_payment_minor bigint check (planned_payment_minor >= 0),
  archived_at timestamptz,
  unique (id, user_id),
  unique (id, user_id, currency)
);

create index accounts_user_idx on public.accounts (user_id);

create table public.balance_snapshots (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  account_id uuid not null,
  amount_minor bigint not null,
  -- Must match the account's currency, so a snapshot can never lose its currency.
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  as_of timestamptz not null,
  source text not null check (source in ('manual', 'onboarding', 'screenshot', 'import', 'demo')),
  foreign key (account_id, user_id, currency)
    references public.accounts (id, user_id, currency) on delete cascade
);

create index balance_snapshots_account_idx on public.balance_snapshots (account_id, as_of desc);

create table public.transactions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  account_id uuid not null,
  amount_minor bigint not null,
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  kind text not null check (kind in (
    'purchase', 'refund', 'income', 'transfer_in', 'transfer_out',
    'settlement_in', 'settlement_out', 'adjustment'
  )),
  merchant text check (length(merchant) <= 120),
  category text check (length(category) <= 60),
  note text check (length(note) <= 500),
  occurred_at timestamptz not null,
  source text not null check (source in ('manual', 'screenshot', 'import', 'demo', 'proposal')),
  status text not null default 'posted' check (status in ('posted', 'pending')),
  -- A purchase made in another currency keeps what the receipt showed.
  original_amount_minor bigint,
  original_currency text check (original_currency ~ '^[A-Z]{3}$'),
  -- Links the two sides of a transfer, e.g. a card payment: checking transfer_out + card transfer_in.
  transfer_group_id uuid,
  -- Set when this transaction paid for a shared expense (FK added with the expenses table).
  expense_id uuid,
  -- One-offs the user marks are left out of daily spend (SPEC §7.4).
  excluded_from_spend boolean not null default false,
  unique (id, user_id),
  foreign key (account_id, user_id, currency)
    references public.accounts (id, user_id, currency) on delete cascade,
  constraint transactions_sign_matches_kind check (
    (kind in ('purchase', 'transfer_out', 'settlement_out') and amount_minor <= 0)
    or (kind in ('refund', 'income', 'transfer_in', 'settlement_in') and amount_minor >= 0)
    or kind = 'adjustment'
  ),
  constraint transactions_original_pair check (
    (original_amount_minor is null) = (original_currency is null)
  )
);

create index transactions_user_time_idx on public.transactions (user_id, occurred_at desc);
create index transactions_account_time_idx on public.transactions (account_id, occurred_at desc);
create index transactions_transfer_idx on public.transactions (transfer_group_id)
  where transfer_group_id is not null;

-- Row-level security: each user sees and changes only their own rows.
alter table public.accounts enable row level security;
alter table public.accounts force row level security;
revoke all on table public.accounts from anon, authenticated, service_role;
grant select, insert, update, delete on table public.accounts to authenticated;
create policy accounts_select_own on public.accounts for select to authenticated
  using ((select auth.uid()) = user_id);
create policy accounts_insert_own on public.accounts for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy accounts_update_own on public.accounts for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy accounts_delete_own on public.accounts for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.balance_snapshots enable row level security;
alter table public.balance_snapshots force row level security;
revoke all on table public.balance_snapshots from anon, authenticated, service_role;
grant select, insert, update, delete on table public.balance_snapshots to authenticated;
create policy balance_snapshots_select_own on public.balance_snapshots for select to authenticated
  using ((select auth.uid()) = user_id);
create policy balance_snapshots_insert_own on public.balance_snapshots for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy balance_snapshots_update_own on public.balance_snapshots for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy balance_snapshots_delete_own on public.balance_snapshots for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.transactions enable row level security;
alter table public.transactions force row level security;
revoke all on table public.transactions from anon, authenticated, service_role;
grant select, insert, update, delete on table public.transactions to authenticated;
create policy transactions_select_own on public.transactions for select to authenticated
  using ((select auth.uid()) = user_id);
create policy transactions_insert_own on public.transactions for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy transactions_update_own on public.transactions for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy transactions_delete_own on public.transactions for delete to authenticated
  using ((select auth.uid()) = user_id);
