-- Two users can't see or change each other's data (SPEC §12 M0 "done when", §2 rule 6, §9).
-- A and B share one group; C is an outsider with a group of their own.
-- Rows are inserted as postgres (bypasses RLS), then every check runs as role authenticated with
-- a user's claims, exactly as the API runs requests (docs/DECISIONS.md D-005).
begin;
create extension if not exists pgtap with schema extensions;
select * from no_plan();

-- Runs a write statement and returns how many rows it touched, under the caller's role.
create function public._test_affected(q text) returns integer
language plpgsql
as $$
declare n integer;
begin
  execute q;
  get diagnostics n = row_count;
  return n;
end;
$$;
grant execute on function public._test_affected(text) to authenticated;

insert into auth.users (id, email, raw_app_meta_data, raw_user_meta_data) values
  ('11111111-1111-4111-8111-111111111111', 'a@isolation.test', '{}', '{}'),
  ('22222222-2222-4222-8222-222222222222', 'b@isolation.test', '{}', '{}'),
  ('33333333-3333-4333-8333-333333333333', 'c@isolation.test', '{}', '{}');

-- Personal data for A and B: one row in every user-owned table.
insert into public.accounts (id, user_id, name, type, currency) values
  ('a0000000-0000-4000-8000-00000000000a', '11111111-1111-4111-8111-111111111111', 'A checking', 'checking', 'USD'),
  ('b0000000-0000-4000-8000-00000000000b', '22222222-2222-4222-8222-222222222222', 'B checking', 'checking', 'USD');
insert into public.balance_snapshots (user_id, account_id, amount_minor, currency, as_of, source) values
  ('11111111-1111-4111-8111-111111111111', 'a0000000-0000-4000-8000-00000000000a', 114000, 'USD', now(), 'manual'),
  ('22222222-2222-4222-8222-222222222222', 'b0000000-0000-4000-8000-00000000000b', 50000, 'USD', now(), 'manual');
insert into public.transactions (id, user_id, account_id, amount_minor, currency, kind, merchant, occurred_at, source) values
  ('a1000000-0000-4000-8000-00000000000a', '11111111-1111-4111-8111-111111111111', 'a0000000-0000-4000-8000-00000000000a', -2340, 'USD', 'purchase', 'Corner Grocer', now(), 'manual'),
  ('b1000000-0000-4000-8000-00000000000b', '22222222-2222-4222-8222-222222222222', 'b0000000-0000-4000-8000-00000000000b', -999, 'USD', 'purchase', 'Book Nook', now(), 'manual');
insert into public.bills (id, user_id, name, amount_minor, currency, type, next_due_on) values
  ('a2000000-0000-4000-8000-00000000000a', '11111111-1111-4111-8111-111111111111', 'Rent', 90000, 'USD', 'housing', current_date + 9),
  ('b2000000-0000-4000-8000-00000000000b', '22222222-2222-4222-8222-222222222222', 'Phone', 3500, 'USD', 'utilities', current_date + 3);
insert into public.bill_occurrences (user_id, bill_id, due_on, amount_minor, currency) values
  ('11111111-1111-4111-8111-111111111111', 'a2000000-0000-4000-8000-00000000000a', current_date + 9, 90000, 'USD'),
  ('22222222-2222-4222-8222-222222222222', 'b2000000-0000-4000-8000-00000000000b', current_date + 3, 3500, 'USD');
insert into public.incomes (user_id, name, amount_minor, currency, pattern, next_on) values
  ('11111111-1111-4111-8111-111111111111', 'Paycheck', 62000, 'USD', 'regular', current_date + 11),
  ('22222222-2222-4222-8222-222222222222', 'Pension', 180000, 'USD', 'fixed', current_date + 5);
insert into public.proposals (user_id, kind, payload, source_lane, dedupe_key) values
  ('11111111-1111-4111-8111-111111111111', 'add_transaction', '{}', 'inbox', 'upload:a:0'),
  ('22222222-2222-4222-8222-222222222222', 'add_transaction', '{}', 'inbox', 'upload:b:0');
insert into public.uploads (id, user_id, image_sha256, width, height, byte_size) values
  ('a5000000-0000-4000-8000-00000000000a', '11111111-1111-4111-8111-111111111111', repeat('a', 64), 390, 844, 1000),
  ('b5000000-0000-4000-8000-00000000000b', '22222222-2222-4222-8222-222222222222', repeat('b', 64), 390, 844, 1000);
insert into public.upload_images (upload_id, user_id, bytes) values
  ('a5000000-0000-4000-8000-00000000000a', '11111111-1111-4111-8111-111111111111', 'ÿd8ffa0'),
  ('b5000000-0000-4000-8000-00000000000b', '22222222-2222-4222-8222-222222222222', 'ÿd8ffb0');
insert into public.llm_usage (user_id, role, model, cost_micro_usd) values
  ('11111111-1111-4111-8111-111111111111', 'reader', 'test/model', 100),
  ('22222222-2222-4222-8222-222222222222', 'reader', 'test/model', 200);

-- Group G1: A (owner), B, and a guest. Group G2: C only.
insert into public.groups (id, created_by, name, kind) values
  ('91000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', 'Flat', 'roommates'),
  ('92000000-0000-4000-8000-000000000002', '33333333-3333-4333-8333-333333333333', 'C trip', 'trip');
insert into public.group_members (id, group_id, user_id, display_name, position, role) values
  ('9a000000-0000-4000-8000-00000000000a', '91000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', 'A', 0, 'owner'),
  ('9b000000-0000-4000-8000-00000000000b', '91000000-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222', 'B', 1, 'member'),
  ('9d000000-0000-4000-8000-00000000000d', '91000000-0000-4000-8000-000000000001', null, 'Guest', 2, 'member'),
  ('9c000000-0000-4000-8000-00000000000c', '92000000-0000-4000-8000-000000000002', '33333333-3333-4333-8333-333333333333', 'C', 0, 'owner');
insert into public.expenses (id, group_id, created_by, payer_member_id, description, total_minor, currency, split_method, occurred_on) values
  ('e1000000-0000-4000-8000-000000000001', '91000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', '9a000000-0000-4000-8000-00000000000a', 'Groceries', 9000, 'USD', 'equal', current_date),
  ('e2000000-0000-4000-8000-000000000002', '92000000-0000-4000-8000-000000000002', '33333333-3333-4333-8333-333333333333', '9c000000-0000-4000-8000-00000000000c', 'Fuel', 4000, 'USD', 'equal', current_date);
insert into public.expense_shares (group_id, expense_id, member_id, amount_minor) values
  ('91000000-0000-4000-8000-000000000001', 'e1000000-0000-4000-8000-000000000001', '9a000000-0000-4000-8000-00000000000a', 3000),
  ('91000000-0000-4000-8000-000000000001', 'e1000000-0000-4000-8000-000000000001', '9b000000-0000-4000-8000-00000000000b', 3000),
  ('91000000-0000-4000-8000-000000000001', 'e1000000-0000-4000-8000-000000000001', '9d000000-0000-4000-8000-00000000000d', 3000),
  ('92000000-0000-4000-8000-000000000002', 'e2000000-0000-4000-8000-000000000002', '9c000000-0000-4000-8000-00000000000c', 4000);
insert into public.settlements (group_id, created_by, from_member_id, to_member_id, amount_minor, currency, occurred_on) values
  ('91000000-0000-4000-8000-000000000001', '22222222-2222-4222-8222-222222222222', '9b000000-0000-4000-8000-00000000000b', '9a000000-0000-4000-8000-00000000000a', 3000, 'USD', current_date);
-- Splits rows (M4): a repeat, an invite and history in A's group G1, and the same in C's G2.
insert into public.recurring_expenses (id, group_id, created_by, payer_member_id, description, total_minor, currency, split_method, freq, anchor_date) values
  ('7a000000-0000-4000-8000-000000000001', '91000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', '9a000000-0000-4000-8000-00000000000a', 'Internet', 6000, 'USD', 'equal', 'monthly', current_date),
  ('7c000000-0000-4000-8000-000000000002', '92000000-0000-4000-8000-000000000002', '33333333-3333-4333-8333-333333333333', '9c000000-0000-4000-8000-00000000000c', 'Van', 4000, 'USD', 'equal', 'weekly', current_date);
insert into public.recurring_expense_shares (group_id, recurring_id, member_id, amount_minor) values
  ('91000000-0000-4000-8000-000000000001', '7a000000-0000-4000-8000-000000000001', '9a000000-0000-4000-8000-00000000000a', 3000),
  ('91000000-0000-4000-8000-000000000001', '7a000000-0000-4000-8000-000000000001', '9b000000-0000-4000-8000-00000000000b', 3000),
  ('92000000-0000-4000-8000-000000000002', '7c000000-0000-4000-8000-000000000002', '9c000000-0000-4000-8000-00000000000c', 4000);
insert into public.group_invites (group_id, created_by, member_id, token_hash) values
  ('91000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', '9d000000-0000-4000-8000-00000000000d', sha256('g1-guest'::bytea));
-- G3: created by A, but B is its only member (A left or was removed). A must not see it.
insert into public.groups (id, created_by, name, kind) values
  ('93000000-0000-4000-8000-000000000003', '11111111-1111-4111-8111-111111111111', 'B house', 'other');
insert into public.group_members (group_id, user_id, display_name, position, role) values
  ('93000000-0000-4000-8000-000000000003', '22222222-2222-4222-8222-222222222222', 'B', 0, 'owner');

-- ===== As user A =====
set local role authenticated;
select set_config('request.jwt.claims', '{"sub":"11111111-1111-4111-8111-111111111111","role":"authenticated"}', true);

select results_eq('select user_id from public.profiles', $$ values ('11111111-1111-4111-8111-111111111111'::uuid) $$, 'A sees only their own profile');
select results_eq('select name from public.accounts', $$ values ('A checking') $$, 'A sees only their own accounts');
select is((select count(*)::int from public.balance_snapshots), 1, 'A sees only their own balance snapshot');
select results_eq('select merchant from public.transactions', $$ values ('Corner Grocer') $$, 'A sees only their own transactions');
select results_eq('select name from public.bills', $$ values ('Rent') $$, 'A sees only their own bills');
select is((select count(*)::int from public.bill_occurrences), 1, 'A sees only their own bill occurrences');
select results_eq('select name from public.incomes', $$ values ('Paycheck') $$, 'A sees only their own incomes');
select is((select count(*)::int from public.proposals), 1, 'A sees only their own proposals');
select results_eq('select name from public.groups', $$ values ('Flat') $$, 'A sees their group, not C''s');
select is((select count(*)::int from public.group_members), 3, 'A sees the 3 members of their group only');
select results_eq('select description from public.expenses', $$ values ('Groceries') $$, 'A sees their group''s expenses, not C''s');
select is((select count(*)::int from public.expense_shares), 3, 'A sees shares of their group only');
select is((select count(*)::int from public.settlements), 1, 'A sees settlements of their group only');
select results_eq('select description from public.recurring_expenses', $$ values ('Internet') $$, 'A sees their group''s repeats only');
select is((select count(*)::int from public.recurring_expense_shares), 2, 'A sees their group''s repeat shares only');
select is((select count(*)::int from public.group_invites), 1, 'A (an owner) sees their group''s open invite only');
select is((select count(*)::int from public.group_activity where group_id <> '91000000-0000-4000-8000-000000000001'), 0, 'A sees only their own group''s history');
select ok((select count(*) from public.group_activity) > 0, 'A sees their group''s history');

select throws_ok(
  $$ insert into public.accounts (user_id, name, type, currency)
     values ('22222222-2222-4222-8222-222222222222', 'planted', 'cash', 'USD') $$,
  '42501', null, 'A cannot create an account owned by B'
);
select throws_ok(
  $$ insert into public.transactions (account_id, amount_minor, currency, kind, occurred_at, source)
     values ('b0000000-0000-4000-8000-00000000000b', -100, 'USD', 'purchase', now(), 'manual') $$,
  '23503', null, 'A cannot attach a transaction to B''s account'
);
select is(public._test_affected($$ update public.accounts set name = 'hacked' where id = 'b0000000-0000-4000-8000-00000000000b' $$), 0, 'A cannot rename B''s account');
select is(public._test_affected($$ update public.transactions set amount_minor = 0 where user_id = '22222222-2222-4222-8222-222222222222' $$), 0, 'A cannot change B''s transactions');
select is(public._test_affected($$ delete from public.bills where user_id = '22222222-2222-4222-8222-222222222222' $$), 0, 'A cannot delete B''s bills');
select is(public._test_affected($$ update public.profiles set buffer_minor = 1 where user_id = '22222222-2222-4222-8222-222222222222' $$), 0, 'A cannot change B''s profile');
select is(public._test_affected($$ update public.expenses set deleted_at = now() where id = 'e2000000-0000-4000-8000-000000000002' $$), 0, 'A cannot delete an expense in C''s group');
select throws_ok(
  $$ delete from public.expenses where id = 'e1000000-0000-4000-8000-000000000001' $$,
  '42501', null, 'expenses are never hard-deleted, even by whoever added them (M4: history keeps them)'
);
select throws_ok(
  $$ truncate public.transactions $$, '42501', null, 'A cannot TRUNCATE (which would ignore RLS)'
);

-- Foreign keys can't be used to reach into another group or bind another person.
select throws_ok(
  $$ update public.transactions set expense_id = 'e2000000-0000-4000-8000-000000000002'
     where id = 'a1000000-0000-4000-8000-00000000000a' $$,
  '42501', null, 'A cannot link their transaction to an expense in C''s group'
);
select lives_ok(
  $$ update public.transactions set expense_id = 'e1000000-0000-4000-8000-000000000001'
     where id = 'a1000000-0000-4000-8000-00000000000a' $$,
  'A can link their transaction to an expense in their own group'
);
select throws_ok(
  $$ insert into public.group_members (group_id, user_id, display_name, position)
     values ('91000000-0000-4000-8000-000000000001', '33333333-3333-4333-8333-333333333333', 'C', 7) $$,
  '42501', null, 'an owner cannot put another person into their group'
);
select throws_ok(
  $$ update public.group_members set user_id = '33333333-3333-4333-8333-333333333333'
     where id = '9d000000-0000-4000-8000-00000000000d' $$,
  '42501', null, 'an owner cannot bind a guest seat to another person'
);
select lives_ok(
  $$ select public.add_guest('91000000-0000-4000-8000-000000000001', 'New guest') $$,
  'an owner can still add a guest (through add_guest since M4)'
);
select is(public._test_affected($$ update public.group_members set display_name = 'Guest P' where id = '9d000000-0000-4000-8000-00000000000d' $$), 1, 'an owner can still rename a seat');
select throws_ok(
  $$ update public.groups set created_by = '33333333-3333-4333-8333-333333333333'
     where id = '91000000-0000-4000-8000-000000000001' $$,
  '42501', null, 'nobody can change who created a group'
);
select is((select count(*)::int from public.groups where id = '93000000-0000-4000-8000-000000000003'), 0, 'a creator who is not a member does not see the group');

-- ===== As user B (member of A's group) =====
reset role;
set local role authenticated;
select set_config('request.jwt.claims', '{"sub":"22222222-2222-4222-8222-222222222222","role":"authenticated"}', true);

select results_eq('select user_id from public.profiles', $$ values ('22222222-2222-4222-8222-222222222222'::uuid) $$, 'B sees only their own profile, not fellow member A''s');
select results_eq('select merchant from public.transactions', $$ values ('Book Nook') $$, 'B does not see A''s transactions');
select results_eq('select name from public.accounts', $$ values ('B checking') $$, 'B does not see A''s accounts');
select results_eq('select image_sha256 from public.uploads', $$ values (repeat('b', 64)) $$, 'B sees only their own uploads');
select results_eq('select upload_id from public.upload_images', $$ values ('b5000000-0000-4000-8000-00000000000b'::uuid) $$, 'B cannot read A''s screenshot');
select results_eq('select cost_micro_usd from public.llm_usage', $$ values (200::bigint) $$, 'B sees only their own AI usage');
select is(public._test_affected($$ delete from public.upload_images where upload_id = 'a5000000-0000-4000-8000-00000000000a' $$), 0, 'B cannot delete A''s screenshot');
select results_eq('select name from public.bills', $$ values ('Phone') $$, 'B does not see A''s bills');
select results_eq('select name from public.incomes', $$ values ('Pension') $$, 'B does not see A''s incomes');
select results_eq('select description from public.expenses', $$ values ('Groceries') $$, 'B sees the shared group expense');
select is((select count(*)::int from public.group_invites), 0, 'B (not an owner) sees no invites, even in their own group');
select is(public._test_affected($$ update public.expenses set total_minor = 1 where id = 'e1000000-0000-4000-8000-000000000001' $$), 0, 'B cannot change an expense A added');
select throws_ok(
  $$ insert into public.group_members (group_id, display_name, position)
     values ('91000000-0000-4000-8000-000000000001', 'Sneaky', 9) $$,
  '42501', null, 'B (not owner) cannot add members'
);
select throws_ok(
  $$ insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
     values ('92000000-0000-4000-8000-000000000002', '9c000000-0000-4000-8000-00000000000c', 'x', 100, 'USD', 'equal', current_date) $$,
  '42501', null, 'B cannot add an expense to a group they are not in'
);

-- ===== As outsider C =====
reset role;
set local role authenticated;
select set_config('request.jwt.claims', '{"sub":"33333333-3333-4333-8333-333333333333","role":"authenticated"}', true);

select results_eq('select description from public.expenses', $$ values ('Fuel') $$, 'C sees only their own group''s expense');
select is((select count(*)::int from public.group_members where group_id = '91000000-0000-4000-8000-000000000001'), 0, 'C cannot see A''s group members');
select is((select count(*)::int from public.settlements), 0, 'C cannot see A''s group settlements');
select results_eq('select description from public.recurring_expenses', $$ values ('Van') $$, 'C sees only their own group''s repeat');
select is((select count(*)::int from public.group_invites), 0, 'C cannot see A''s invites');
select is((select count(*)::int from public.group_activity where group_id = '91000000-0000-4000-8000-000000000001'), 0, 'C cannot see A''s group history');
select is((select count(*)::int from public.accounts), 0, 'C sees no one else''s accounts');

-- ===== With no login (anon) =====
reset role;
set local role anon;
select throws_ok('select * from public.accounts', '42501', null, 'anon cannot read accounts at all');
select throws_ok('select * from public.expenses', '42501', null, 'anon cannot read expenses at all');

reset role;
select * from finish();
rollback;
