-- Splits rules (SPEC §7.2, §2 rule 6; DECISIONS D-018): groups, guests, invites, leaving,
-- the group's history, soft deletes, disputes, repeats and the checks that keep splits adding up.
-- A owns the group, B joins by invite, C is an outsider, D tries to reuse an invite.
-- Setup runs as postgres; checks run as role authenticated with each user's claims, as the API
-- runs requests. Deferred checks are switched to immediate after setup, so every statement is
-- checked as if it committed.
begin;
create extension if not exists pgtap with schema extensions;
select * from no_plan();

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

create function public._login(uid uuid) returns void
language sql
as $$
  select set_config('request.jwt.claims',
    case when uid is null then '' else json_build_object('sub', uid, 'role', 'authenticated')::text end,
    true);
$$;
grant execute on function public._login(uuid) to authenticated;

-- Runs statements as one unit with the deferred checks fired at the end, the way the API's
-- request transaction does (separate statements, checked at commit).
create function public._run(variadic q text[]) returns void
language plpgsql
as $$
declare stmt text;
begin
  set constraints all deferred;
  foreach stmt in array q loop
    execute stmt;
  end loop;
  set constraints all immediate;
end;
$$;
grant execute on function public._run(text[]) to authenticated;

-- Ids made during the test, readable by every role.
create temporary table _ids (k text primary key, v uuid);
grant select, insert on _ids to authenticated;

insert into auth.users (id, email, raw_app_meta_data, raw_user_meta_data) values
  ('a1111111-1111-4111-8111-111111111111', 'a@splits.test', '{}', '{}'),
  ('b2222222-2222-4222-8222-222222222222', 'b@splits.test', '{}', '{}'),
  ('c3333333-3333-4333-8333-333333333333', 'c@splits.test', '{}', '{}'),
  ('d4444444-4444-4444-8444-444444444444', 'd@splits.test', '{}', '{}');
insert into public.accounts (id, user_id, name, type, currency) values
  ('ab000000-0000-4000-8000-0000000000a1', 'a1111111-1111-4111-8111-111111111111', 'A checking', 'checking', 'USD'),
  ('ab000000-0000-4000-8000-0000000000a2', 'a1111111-1111-4111-8111-111111111111', 'A euros', 'checking', 'EUR'),
  ('bb000000-0000-4000-8000-0000000000b1', 'b2222222-2222-4222-8222-222222222222', 'B checking', 'checking', 'USD');

set constraints all immediate;

-- ===== A creates a group and adds guests =====
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');

insert into _ids select 'g', public.create_group('Flat', 'roommates', 'A');
select is((select role from public.group_members where group_id = (select v from _ids where k = 'g') and display_name = 'A'),
  'owner', 'create_group makes the caller the first owner');
select is((select action from public.group_activity where group_id = (select v from _ids where k = 'g') order by seq limit 1),
  'group_created', 'creating a group is the first history entry');
select throws_ok(
  $$ insert into public.groups (name) values ('direct') $$, '42501', null,
  'groups are created only through create_group'
);
select throws_ok(
  $$ insert into public.group_members (group_id, display_name, position, role)
     values ((select v from _ids where k = 'g'), 'Sneaky owner', 5, 'owner') $$, '42501', null,
  'nobody inserts seats directly (no role or login can be chosen)'
);
insert into _ids select 'seat_b', public.add_guest((select v from _ids where k = 'g'), 'Bea');
insert into _ids select 'seat_g', public.add_guest((select v from _ids where k = 'g'), 'Guest G');
insert into _ids select 'seat_h', public.add_guest((select v from _ids where k = 'g'), 'Guest H');
select is((select position from public.group_members where id = (select v from _ids where k = 'seat_h')),
  3, 'add_guest puts the new seat last');
select throws_ok(
  $$ update public.group_members set role = 'owner' where id = (select v from _ids where k = 'seat_g') $$,
  '42501', null, 'roles change only through set_member_role (it takes the group lock)'
);
select throws_ok(
  $$ select public.set_member_role((select v from _ids where k = 'seat_g'), 'owner') $$,
  'SP409', null, 'a guest seat can''t be made an owner, so whoever claims it is not an owner'
);
select is((select role from public.group_members where id = (select v from _ids where k = 'seat_g')),
  'member', 'the guest seat is still a plain member');

-- Invites: only a hash reaches the database; issuing again stops the earlier link.
select isnt(public.issue_invite((select v from _ids where k = 'seat_b'), sha256('tok-b-old'::bytea)), null,
  'an owner makes an invite link for a guest seat');
select isnt(public.issue_invite((select v from _ids where k = 'seat_b'), sha256('tok-b'::bytea)), null,
  'making a new link for the same seat works');
select is((select count(*)::int from public.group_invites where member_id = (select v from _ids where k = 'seat_b') and revoked_at is null and used_at is null),
  1, 'only the newest link for a seat is open');
select throws_ok(
  $$ select token_hash from public.group_invites $$, '42501', null,
  'not even an owner can read invite hashes'
);
select throws_ok(
  $$ select public.issue_invite((select id from public.group_members where display_name = 'A' and group_id = (select v from _ids where k = 'g')), sha256('x'::bytea)) $$,
  'SP409', null, 'a seat that already has a person cannot get an invite'
);

-- ===== C (outsider) =====
reset role;
set local role authenticated;
select public._login('c3333333-3333-4333-8333-333333333333');
select throws_ok(
  $$ select public.add_guest((select v from _ids where k = 'g'), 'x') $$, 'SP404', null,
  'an outsider cannot add guests'
);
select throws_ok(
  $$ select public.issue_invite((select v from _ids where k = 'seat_g'), sha256('c'::bytea)) $$, 'SP404', null,
  'an outsider cannot make invite links'
);
select is((select count(*)::int from public.group_members where group_id = (select v from _ids where k = 'g')), 0,
  'an outsider sees no seats');
select is((select count(*)::int from public.group_activity where group_id = (select v from _ids where k = 'g')), 0,
  'an outsider sees no history');
select is((select count(*)::int from public.invite_preview(sha256('nope'::bytea))), 0,
  'an unknown link shows nothing');
select is((select state from public.invite_preview(sha256('tok-b-old'::bytea))), 'gone',
  'a stopped link says it no longer works');
select is((select group_name from public.invite_preview(sha256('tok-b-old'::bytea))), null,
  'a stopped link shows no names');
select throws_ok(
  $$ select public.claim_invite(sha256('tok-b-old'::bytea)) $$, 'SP410', null,
  'a stopped link cannot be used'
);

-- ===== B joins by invite =====
reset role;
set local role authenticated;
select public._login('b2222222-2222-4222-8222-222222222222');
select results_eq(
  $$ select group_id, group_name, seat_name, inviter_name, member_count, state from public.invite_preview(sha256('tok-b'::bytea)) $$,
  $$ values (null::uuid, 'Flat'::text, 'Bea'::text, 'A'::text, 4, 'ok'::text) $$,
  'a live link shows the group, the seat and who sent it, and nothing with money'
);
select is(public.claim_invite(sha256('tok-b'::bytea)), (select v from _ids where k = 'g'),
  'B joins with the link');
select is((select display_name from public.group_members where user_id = 'b2222222-2222-4222-8222-222222222222'),
  'Bea', 'B takes the seat the link was for');
select throws_ok(
  $$ select public.claim_invite(sha256('tok-b'::bytea)) $$, 'SP409', null,
  'someone already in the group cannot claim again'
);
select results_eq($$ select state, group_id from public.invite_preview(sha256('tok-b'::bytea)) $$,
  $$ values ('member'::text, (select v from _ids where k = 'g')) $$,
  'the preview tells a member they are already in, and which group to open');
select is((select count(*)::int from public.group_invites), 0, 'a member who is not an owner sees no invites');
select lives_ok(
  $$ select public.rename_my_seat((select v from _ids where k = 'g'), 'Bea K') $$,
  'the person in a seat can rename it'
);
select is(public._test_affected($$ update public.group_members set display_name = 'hacked' where display_name = 'A' $$),
  0, 'a member cannot rename someone else''s seat');

-- ===== D tries the used link =====
reset role;
set local role authenticated;
select public._login('d4444444-4444-4444-8444-444444444444');
select throws_ok(
  $$ select public.claim_invite(sha256('tok-b'::bytea)) $$, 'SP410', null,
  'a link works once'
);
reset role;
insert into public.group_invites (group_id, created_by, member_id, token_hash, expires_at)
values ((select v from _ids where k = 'g'), 'a1111111-1111-4111-8111-111111111111',
        (select v from _ids where k = 'seat_h'), sha256('tok-h-expired'::bytea), now() - interval '1 minute');
set local role authenticated;
select public._login('d4444444-4444-4444-8444-444444444444');
select throws_ok(
  $$ select public.claim_invite(sha256('tok-h-expired'::bytea)) $$, 'SP410', null,
  'an expired link cannot be used'
);

-- ===== Expenses: shares must add up, history is written, deletes are soft =====
reset role;
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
select throws_ok(
  $$ select public._run(
       'with x as (insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
          values ((select v from _ids where k = ''g''), public.my_seat((select v from _ids where k = ''g'')), ''Bad'', 9000, ''USD'', ''equal'', current_date) returning id)
        insert into _ids select ''bad'', id from x',
       'insert into public.expense_shares (group_id, expense_id, member_id, amount_minor)
        values ((select v from _ids where k = ''g''), (select v from _ids where k = ''bad''), public.my_seat((select v from _ids where k = ''g'')), 8999)') $$,
  '23514', null, 'shares that do not add up to the total are refused'
);
select throws_ok(
  $$ select public._run(
       'with x as (insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
          values ((select v from _ids where k = ''g''), public.my_seat((select v from _ids where k = ''g'')), ''Bad sign'', 100, ''USD'', ''exact'', current_date) returning id)
        insert into _ids select ''bad2'', id from x',
       'insert into public.expense_shares (group_id, expense_id, member_id, amount_minor)
        select (select v from _ids where k = ''g''), (select v from _ids where k = ''bad2''), m.id, case when m.display_name = ''A'' then 200 else -100 end
        from public.group_members m where m.group_id = (select v from _ids where k = ''g'') and m.display_name in (''A'', ''Bea K'')') $$,
  '23514', null, 'a share with the opposite sign to the total is refused'
);
select throws_ok(
  $$ insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
     values ((select v from _ids where k = 'g'), public.my_seat((select v from _ids where k = 'g')), 'No shares', 100, 'USD', 'equal', current_date) $$,
  '23514', null, 'an expense with no shares is refused'
);
select public._run(
  'with x as (insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
     values ((select v from _ids where k = ''g''), public.my_seat((select v from _ids where k = ''g'')), ''Dinner'', 6000, ''USD'', ''equal'', current_date) returning id)
   insert into _ids select ''dinner'', id from x',
  'insert into public.expense_shares (group_id, expense_id, member_id, amount_minor)
   select (select v from _ids where k = ''g''), (select v from _ids where k = ''dinner''), m.id, 3000
   from public.group_members m where m.group_id = (select v from _ids where k = ''g'') and m.display_name in (''A'', ''Bea K'')');
select is((select created_by_member_id from public.expenses where id = (select v from _ids where k = 'dinner')),
  public.my_seat((select v from _ids where k = 'g')), 'who added an expense is stamped as their seat');
select results_eq(
  $$ select action, (snapshot ->> 'total_minor')::bigint, jsonb_array_length(snapshot -> 'shares')
     from public.group_activity where expense_id = (select v from _ids where k = 'dinner') $$,
  $$ values ('expense_added'::text, 6000::bigint, 2) $$,
  'adding an expense writes one history row with the full split'
);
select throws_ok(
  $$ insert into public.group_activity (group_id, action) values ((select v from _ids where k = 'g'), 'expense_added') $$,
  '42501', null, 'nobody writes history directly'
);
select throws_ok(
  $$ delete from public.group_activity $$, '42501', null, 'nobody deletes history'
);
-- A personal purchase links to the expense in its own currency, once.
select lives_ok(
  $$ insert into public.transactions (account_id, amount_minor, currency, kind, occurred_at, source, expense_id)
     values ('ab000000-0000-4000-8000-0000000000a1', -6000, 'USD', 'purchase', now(), 'manual', (select v from _ids where k = 'dinner')) $$,
  'the payer links their own purchase to the expense'
);
select throws_ok(
  $$ insert into public.transactions (account_id, amount_minor, currency, kind, occurred_at, source, expense_id)
     values ('ab000000-0000-4000-8000-0000000000a1', -6000, 'USD', 'purchase', now(), 'manual', (select v from _ids where k = 'dinner')) $$,
  '23505', null, 'one person links an expense once (a refund is its own expense)'
);
select throws_ok(
  $$ insert into public.transactions (account_id, amount_minor, currency, kind, occurred_at, source, expense_id)
     values ('ab000000-0000-4000-8000-0000000000a2', -6000, 'EUR', 'purchase', now(), 'manual', (select v from _ids where k = 'dinner')) $$,
  '42501', null, 'a purchase in another currency cannot link to the expense'
);

-- Edits replace the split; the history keeps every version.
select throws_ok(
  $$ update public.expenses set total_minor = 6600 where id = (select v from _ids where k = 'dinner') $$,
  '23514', null, 'changing the total without changing the split is refused'
);
select is((select count(*)::int from public.group_activity where expense_id = (select v from _ids where k = 'dinner')), 1,
  'nothing was logged for an edit that was refused');
select lives_ok(
  $$ select public._run(
       'update public.expenses set total_minor = 6600 where id = (select v from _ids where k = ''dinner'')',
       'update public.expenses set total_minor = 6600 where id = (select v from _ids where k = ''dinner'')',
       'delete from public.expense_shares where expense_id = (select v from _ids where k = ''dinner'')',
       'insert into public.expense_shares (group_id, expense_id, member_id, amount_minor)
        select (select v from _ids where k = ''g''), (select v from _ids where k = ''dinner''), m.id, 3300
        from public.group_members m where m.group_id = (select v from _ids where k = ''g'') and m.display_name in (''A'', ''Bea K'')') $$,
  'whoever added an expense can change its total and split together (logged once)'
);
select results_eq(
  $$ select action, (snapshot ->> 'total_minor')::bigint from public.group_activity
     where expense_id = (select v from _ids where k = 'dinner') order by seq $$,
  $$ values ('expense_added'::text, 6000::bigint), ('expense_edited'::text, 6600::bigint) $$,
  'the edit is logged with the new version, and the old one stays'
);
select throws_ok(
  $$ update public.expenses set currency = 'EUR' where id = (select v from _ids where k = 'dinner') $$,
  '42501', null, 'an expense''s currency is fixed once added'
);
select is(public._test_affected($$ update public.expenses set deleted_at = now() - interval '9 days' where id = (select v from _ids where k = 'dinner') $$),
  1, 'whoever added an expense can delete it');
select ok((select deleted_at > now() - interval '1 minute' from public.expenses where id = (select v from _ids where k = 'dinner')),
  'a delete is stamped now, never backdated');
select is((select action from public.group_activity where expense_id = (select v from _ids where k = 'dinner') order by seq desc limit 1),
  'expense_deleted', 'the delete is in the history');
select is(public._test_affected($$ update public.expenses set deleted_at = null where id = (select v from _ids where k = 'dinner') $$),
  0, 'a deleted expense stays deleted');
select throws_ok(
  $$ delete from public.expenses where id = (select v from _ids where k = 'dinner') $$, '42501', null,
  'expenses are never hard-deleted'
);

-- ===== B adds an expense; the owner can fix it, another member can't =====
reset role;
set local role authenticated;
select public._login('b2222222-2222-4222-8222-222222222222');
select public._run(
  'with x as (insert into public.expenses (group_id, payer_member_id, description, total_minor, currency, split_method, occurred_on)
     values ((select v from _ids where k = ''g''), public.my_seat((select v from _ids where k = ''g'')), ''Taxi'', 3000, ''USD'', ''equal'', current_date) returning id)
   insert into _ids select ''taxi'', id from x',
  'insert into public.expense_shares (group_id, expense_id, member_id, amount_minor)
   select (select v from _ids where k = ''g''), (select v from _ids where k = ''taxi''), m.id, 1500
   from public.group_members m where m.group_id = (select v from _ids where k = ''g'') and m.display_name in (''A'', ''Bea K'')');
select lives_ok(
  $$ insert into public.transactions (account_id, amount_minor, currency, kind, occurred_at, source, expense_id)
     values ('bb000000-0000-4000-8000-0000000000b1', -3000, 'USD', 'purchase', now(), 'manual', (select v from _ids where k = 'taxi')) $$,
  'B links their purchase'
);
select is(public.expense_linked_by_others((select v from _ids where k = 'dinner')), false,
  'a member who can''t edit an expense learns nothing about anyone''s own spending');
select throws_ok(
  $$ insert into public.settlements (group_id, from_member_id, to_member_id, amount_minor, currency, occurred_on)
     values ((select v from _ids where k = 'g'), (select v from _ids where k = 'seat_g'), (select v from _ids where k = 'seat_h'), 500, 'USD', current_date) $$,
  '42501', null, 'a member cannot record a payment they are not part of'
);
select throws_ok(
  $$ insert into public.settlements (group_id, from_member_id, to_member_id, amount_minor, currency, occurred_on, status, disputed_by_member_id)
     values ((select v from _ids where k = 'g'), public.my_seat((select v from _ids where k = 'g')), (select id from public.group_members where display_name = 'A' and group_id = (select v from _ids where k = 'g')), 500, 'USD', current_date, 'disputed', public.my_seat((select v from _ids where k = 'g'))) $$,
  '42501', null, 'a payment cannot be recorded as already disputed'
);
with x as (
  insert into public.settlements (group_id, from_member_id, to_member_id, amount_minor, currency, occurred_on)
  values ((select v from _ids where k = 'g'), public.my_seat((select v from _ids where k = 'g')),
          (select id from public.group_members where display_name = 'A' and group_id = (select v from _ids where k = 'g')),
          1500, 'USD', current_date)
  returning id)
insert into _ids select 'pay_b', id from x;
select throws_ok(
  $$ select public.dispute_settlement((select v from _ids where k = 'pay_b')) $$, 'SP403', null,
  'whoever recorded a payment cannot dispute it'
);

reset role;
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
select is(public._test_affected($$ update public.expenses set description = 'Taxi home' where id = (select v from _ids where k = 'taxi') $$),
  1, 'an owner can fix an expense someone else added');
select lives_ok(
  $$ select public.dispute_settlement((select v from _ids where k = 'pay_b')) $$,
  'the other person in a payment can dispute it'
);
select results_eq(
  $$ select status, disputed_by_member_id = public.my_seat(group_id) from public.settlements where id = (select v from _ids where k = 'pay_b') $$,
  $$ values ('disputed'::text, true) $$, 'the payment is marked disputed, by A'
);
select is((select action from public.group_activity where settlement_id = (select v from _ids where k = 'pay_b') order by seq desc limit 1),
  'settlement_disputed', 'the dispute is in the history');
select lives_ok(
  $$ select public.withdraw_dispute((select v from _ids where k = 'pay_b')) $$,
  'whoever disputed it can withdraw the dispute'
);
select is((select status from public.settlements where id = (select v from _ids where k = 'pay_b')), 'recorded',
  'withdrawing puts it back');
with x as (
  insert into public.settlements (group_id, from_member_id, to_member_id, amount_minor, currency, occurred_on)
  values ((select v from _ids where k = 'g'), (select v from _ids where k = 'seat_g'), (select v from _ids where k = 'seat_h'), 700, 'USD', current_date)
  returning id)
insert into _ids select 'pay_g', id from x;
select isnt((select v from _ids where k = 'pay_g'), null, 'an owner can record a payment between two guests');
select throws_ok(
  $$ update public.settlements set status = 'disputed' where id = (select v from _ids where k = 'pay_b') $$,
  '42501', null, 'status changes only through the dispute functions'
);

-- ===== C (outsider) can't touch any of it =====
reset role;
set local role authenticated;
select public._login('c3333333-3333-4333-8333-333333333333');
select throws_ok(
  $$ select public.dispute_settlement((select v from _ids where k = 'pay_b')) $$, 'SP404', null,
  'an outsider cannot dispute (and cannot tell the payment exists)'
);
select is(public._test_affected($$ update public.expenses set description = 'x' where id = (select v from _ids where k = 'taxi') $$),
  0, 'an outsider cannot change an expense');
select throws_ok(
  $$ select public.post_recurring_expense(gen_random_uuid(), current_date) $$, 'SP404', null,
  'an outsider cannot post a repeat'
);

-- ===== Repeats =====
reset role;
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
select public._run(
  'with x as (insert into public.recurring_expenses (group_id, payer_member_id, description, total_minor, currency, split_method, freq, anchor_date)
     values ((select v from _ids where k = ''g''), public.my_seat((select v from _ids where k = ''g'')), ''Internet'', 6000, ''USD'', ''equal'', ''monthly'', current_date - 40) returning id)
   insert into _ids select ''rep'', id from x',
  'insert into public.recurring_expense_shares (group_id, recurring_id, member_id, amount_minor)
   select (select v from _ids where k = ''g''), (select v from _ids where k = ''rep''), m.id, 3000
   from public.group_members m where m.group_id = (select v from _ids where k = ''g'') and m.display_name in (''A'', ''Bea K'')');
select is((select action from public.group_activity where recurring_id = (select v from _ids where k = 'rep')), 'repeat_added',
  'adding a repeat is in the history');
select is(public.post_recurring_expense((select v from _ids where k = 'rep'), current_date - 39), 'not_a_date',
  'a date that is not one of the repeat''s dates is refused');
select is(public.post_recurring_expense((select v from _ids where k = 'rep'), current_date + 30), 'not_due',
  'a date more than a day ahead is refused');

reset role;
set local role authenticated;
select public._login('b2222222-2222-4222-8222-222222222222');
select is(public.post_recurring_expense((select v from _ids where k = 'rep'), current_date - 40), 'posted',
  'any member opening the group posts a due date');
set constraints all immediate;
select results_eq(
  $$ select e.created_by_member_id is null, e.total_minor, (select count(*)::int from public.expense_shares s where s.expense_id = e.id)
     from public.expenses e where e.recurring_id = (select v from _ids where k = 'rep') $$,
  $$ values (true, 6000::bigint, 2) $$,
  'a posted date copies the stored split and has no person as its creator'
);
select results_eq(
  $$ select action, actor_member_id is null from public.group_activity
     where recurring_id = (select v from _ids where k = 'rep') and expense_id is not null $$,
  $$ values ('repeat_posted'::text, true) $$,
  'a posted date is logged as posted automatically'
);
select is(public.post_recurring_expense((select v from _ids where k = 'rep'), current_date - 40), 'not_due',
  'a date posts once');
select throws_ok(
  $$ select public.stop_repeat((select v from _ids where k = 'rep'), current_date) $$, 'SP403', null,
  'a member who did not add a repeat cannot stop it'
);
reset role;
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
select lives_ok($$ select public.stop_repeat((select v from _ids where k = 'rep'), current_date) $$, 'whoever added it can stop it');
select throws_ok(
  $$ update public.recurring_expenses set ended_at = null $$, '42501', null, 'stopping is final'
);

select ok(public.is_repeat_date('monthly', '2027-01-31', '2027-02-28'), 'monthly on the 31st falls on Feb 28');
select ok(public.is_repeat_date('monthly', '2027-01-31', '2028-02-29'), 'and on Feb 29 in a leap year');
select ok(not public.is_repeat_date('monthly', '2027-01-31', '2027-02-27'), 'not on Feb 27');
select ok(public.is_repeat_date('monthly', '2027-01-31', '2027-03-31'), 'and back to the 31st in March');
select ok(not public.is_repeat_date('monthly', '2027-01-31', '2026-12-31'), 'never before the first date');
select ok(public.is_repeat_date('biweekly', '2027-01-01', '2027-01-15') and not public.is_repeat_date('biweekly', '2027-01-01', '2027-01-08'),
  'every 2 weeks means 14 days apart');

select ok(not has_function_privilege('authenticated', 'public.group_has_other_logins(uuid)', 'EXECUTE'),
  'signed-in users can''t ask about logins in a group they may not be in');

-- ===== Column privileges: what the API can't set =====
reset role;
select ok(not has_column_privilege('authenticated', 'public.settlements', 'status', 'INSERT'), 'status is not insertable');
select ok(not has_column_privilege('authenticated', 'public.settlements', 'disputed_by_member_id', 'UPDATE'), 'disputes are not updatable directly');
select ok(not has_column_privilege('authenticated', 'public.expenses', 'recurring_id', 'INSERT'), 'recurring_id is not insertable');
select ok(not has_column_privilege('authenticated', 'public.expenses', 'created_by_member_id', 'INSERT'), 'the creator seat is not insertable');
select ok(not has_column_privilege('authenticated', 'public.expenses', 'created_by', 'UPDATE'), 'who added an expense is not updatable');
select ok(not has_column_privilege('authenticated', 'public.group_members', 'user_id', 'UPDATE'), 'nobody binds a login to a seat directly');
select ok(not has_table_privilege('authenticated', 'public.group_activity', 'INSERT, UPDATE, DELETE'), 'history is read-only');

-- ===== Leaving and removing =====
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
select throws_ok(
  $$ select public.set_member_role(public.my_seat((select v from _ids where k = 'g')), 'member') $$,
  'SP409', null, 'the last owner cannot step down'
);
select is(public.expense_linked_by_others((select v from _ids where k = 'taxi')), true,
  'A can tell that someone else (B) has the taxi in their own spending, without learning who');
select is(public.expense_linked_by_others((select v from _ids where k = 'dinner')), false,
  'only A''s own purchase links the dinner');
select throws_ok(
  $$ select public.leave_group((select v from _ids where k = 'g')) $$, 'SP409', null,
  'the last owner cannot leave while someone else is in the group'
);
select throws_ok(
  $$ select public.delete_group((select v from _ids where k = 'g')) $$, 'SP409', null,
  'an owner cannot delete a group someone else is still in'
);
select throws_ok(
  $$ delete from public.groups where id = (select v from _ids where k = 'g') $$, '42501', null,
  'groups are deleted only through delete_group'
);
select lives_ok(
  $$ select public.remove_member((select id from public.group_members where display_name = 'Bea K' and group_id = (select v from _ids where k = 'g'))) $$,
  'an owner can remove a member'
);
select results_eq(
  $$ select user_id is null, left_at is not null, role from public.group_members where display_name = 'Bea K' $$,
  $$ values (true, true, 'member'::text) $$, 'the removed person''s seat is a guest again, marked as left'
);
select is((select action from public.group_activity where group_id = (select v from _ids where k = 'g') and action in ('member_left', 'member_removed') order by seq desc limit 1),
  'member_removed', 'the removal is in the history');

reset role;
set local role authenticated;
select public._login('b2222222-2222-4222-8222-222222222222');
select is((select count(*)::int from public.groups where id = (select v from _ids where k = 'g')), 0,
  'someone removed from a group no longer sees it');
select is((select expense_id from public.transactions where id is not null and account_id = 'bb000000-0000-4000-8000-0000000000b1'), null,
  'their purchase no longer links to the group''s expense');
select lives_ok(
  $$ update public.transactions set merchant = 'still mine' where account_id = 'bb000000-0000-4000-8000-0000000000b1' $$,
  'and they can still edit their own purchase'
);

-- ===== Deleting a guest seat and the group =====
reset role;
set local role authenticated;
select public._login('a1111111-1111-4111-8111-111111111111');
insert into _ids select 'seat_new', public.add_guest((select v from _ids where k = 'g'), 'Typo');
select is(public._test_affected($$ delete from public.group_members where id = (select v from _ids where k = 'seat_new') $$),
  1, 'an owner can delete a guest seat with no history (its history entry does not block it)');
select is(public._test_affected($$ delete from public.group_members where display_name = 'A' and group_id = (select v from _ids where k = 'g') $$),
  0, 'a seat with a person in it cannot be deleted');
select lives_ok(
  $$ select public.delete_group((select v from _ids where k = 'g')) $$,
  'an owner alone with guests can delete the group, with everything in it'
);
reset role;
select results_eq(
  $$ select (select count(*) from public.groups where id = (select v from _ids where k = 'g'))
          + (select count(*) from public.group_members where group_id = (select v from _ids where k = 'g'))
          + (select count(*) from public.expenses where group_id = (select v from _ids where k = 'g'))
          + (select count(*) from public.settlements where group_id = (select v from _ids where k = 'g'))
          + (select count(*) from public.recurring_expenses where group_id = (select v from _ids where k = 'g'))
          + (select count(*) from public.group_activity where group_id = (select v from _ids where k = 'g')) $$,
  $$ values (0::bigint) $$, 'nothing of the deleted group is left'
);
select is((select expense_id from public.transactions where account_id = 'ab000000-0000-4000-8000-0000000000a1'), null,
  'the owner''s own purchase stays, unlinked');

-- ===== A removed owner's links stop working; leaving stops repeats they're in =====
reset role;
insert into auth.users (id, email, raw_app_meta_data, raw_user_meta_data) values
  ('e5555555-5555-4555-8555-555555555555', 'e@splits.test', '{}', '{}'),
  ('f6666666-6666-4666-8666-666666666666', 'f@splits.test', '{}', '{}');
set local role authenticated;
select public._login('e5555555-5555-4555-8555-555555555555');
insert into _ids select 'g3', public.create_group('Club', 'other', 'Eve');
insert into _ids select 'seat_f', public.add_guest((select v from _ids where k = 'g3'), 'Fay');
insert into _ids select 'seat_spare', public.add_guest((select v from _ids where k = 'g3'), 'Spare');
select isnt(public.issue_invite((select v from _ids where k = 'seat_f'), sha256('tok-f'::bytea)), null, 'Eve invites Fay');
reset role;
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
select is(public.claim_invite(sha256('tok-f'::bytea)), (select v from _ids where k = 'g3'), 'Fay joins');
reset role;
set local role authenticated;
select public._login('e5555555-5555-4555-8555-555555555555');
select lives_ok($$ select public.set_member_role((select v from _ids where k = 'seat_f'), 'owner') $$, 'Eve makes Fay an owner');
select isnt(public.issue_invite((select v from _ids where k = 'seat_spare'), sha256('tok-spare'::bytea)), null,
  'Eve makes a link for the spare seat');
select public._run(
  'with x as (insert into public.recurring_expenses (group_id, payer_member_id, description, total_minor, currency, split_method, freq, anchor_date)
     values ((select v from _ids where k = ''g3''), public.my_seat((select v from _ids where k = ''g3'')), ''Gym'', 4000, ''USD'', ''equal'', ''weekly'', current_date + 1) returning id)
   insert into _ids select ''rep3'', id from x',
  'insert into public.recurring_expense_shares (group_id, recurring_id, member_id, amount_minor)
   select (select v from _ids where k = ''g3''), (select v from _ids where k = ''rep3''), m.id, 2000
   from public.group_members m where m.group_id = (select v from _ids where k = ''g3'') and m.display_name in (''Eve'', ''Fay'')');
reset role;
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
select lives_ok($$ select public.remove_member((select id from public.group_members where display_name = 'Eve' and group_id = (select v from _ids where k = 'g3'))) $$,
  'Fay (an owner) removes Eve');
select is((select ended_on from public.recurring_expenses where id = (select v from _ids where k = 'rep3')), current_date,
  'a repeat the removed person was in stops, so nobody keeps being charged for it');
select results_eq(
  $$ select snapshot ->> 'reason', snapshot ->> 'display_name', actor_member_id is null
     from public.group_activity where recurring_id = (select v from _ids where k = 'rep3') and action = 'repeat_stopped' $$,
  $$ values ('member_removed'::text, 'Eve'::text, true) $$,
  'the history says it stopped because Eve was removed (not that someone stopped it)'
);
reset role;
select ok((select revoked_at is not null from public.group_invites where token_hash = sha256('tok-spare'::bytea)),
  'links the removed owner made are stopped for good');
reset role;
set local role authenticated;
select public._login('e5555555-5555-4555-8555-555555555555');
select is((select state from public.invite_preview(sha256('tok-spare'::bytea))), 'gone',
  'a link made by someone who is no longer an owner shows as no longer working');
select throws_ok(
  $$ select public.claim_invite(sha256('tok-spare'::bytea)) $$, 'SP410', null,
  'a removed owner cannot use a link they made to get back in'
);
-- A demoted owner's links stay dead even if they're made owner again.
reset role;
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
insert into _ids select 'seat_spare2', public.add_guest((select v from _ids where k = 'g3'), 'Spare 2');
select public.set_member_role((select v from _ids where k = 'seat_f'), 'owner');
reset role;
insert into auth.users (id, email, raw_app_meta_data, raw_user_meta_data) values
  ('a7777777-7777-4777-8777-777777777777', 'g@splits.test', '{}', '{}');
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
select isnt(public.issue_invite((select v from _ids where k = 'seat_spare'), sha256('tok-g'::bytea)), null, 'Fay invites a new person');
reset role;
set local role authenticated;
select public._login('a7777777-7777-4777-8777-777777777777');
select is(public.claim_invite(sha256('tok-g'::bytea)), (select v from _ids where k = 'g3'), 'Gil joins');
reset role;
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
select lives_ok($$ select public.set_member_role((select v from _ids where k = 'seat_spare'), 'owner') $$, 'Fay makes Gil an owner');
reset role;
set local role authenticated;
select public._login('a7777777-7777-4777-8777-777777777777');
select isnt(public.issue_invite((select v from _ids where k = 'seat_spare2'), sha256('tok-gil'::bytea)), null, 'Gil makes a link');
reset role;
set local role authenticated;
select public._login('f6666666-6666-4666-8666-666666666666');
select lives_ok($$ select public.set_member_role((select v from _ids where k = 'seat_spare'), 'member') $$, 'Fay steps Gil down');
select lives_ok($$ select public.set_member_role((select v from _ids where k = 'seat_spare'), 'owner') $$, 'and makes Gil an owner again');
reset role;
select ok((select revoked_at is not null from public.group_invites where token_hash = sha256('tok-gil'::bytea)),
  'the link Gil made before stepping down stays stopped');

-- ===== Account deletion keeps every group owned, or removes groups nobody can reach =====
reset role;
select public._login(null);
set constraints all immediate;  -- delete_group deferred the owner check for this transaction
with x as (
  insert into public.groups (created_by, name) values ('c3333333-3333-4333-8333-333333333333', 'Trip') returning id)
insert into _ids select 'g2', id from x;
insert into public.group_members (group_id, user_id, display_name, position, role) values
  ((select v from _ids where k = 'g2'), 'c3333333-3333-4333-8333-333333333333', 'C', 0, 'owner'),
  ((select v from _ids where k = 'g2'), 'd4444444-4444-4444-8444-444444444444', 'D', 1, 'member');
select public._run(
  'with x as (insert into public.recurring_expenses (group_id, created_by, payer_member_id, description, total_minor, currency, split_method, freq, anchor_date)
     values ((select v from _ids where k = ''g2''), ''c3333333-3333-4333-8333-333333333333'', (select id from public.group_members where display_name = ''C'' and group_id = (select v from _ids where k = ''g2'')), ''Van'', 1000, ''USD'', ''equal'', ''weekly'', current_date + 3) returning id)
   insert into _ids select ''rep_c'', id from x',
  'insert into public.recurring_expense_shares (group_id, recurring_id, member_id, amount_minor)
   select (select v from _ids where k = ''g2''), (select v from _ids where k = ''rep_c''), m.id, 500
   from public.group_members m where m.group_id = (select v from _ids where k = ''g2'')');
insert into public.group_members (group_id, display_name, position) values
  ((select v from _ids where k = 'g2'), 'Guest Q', 2);
insert into public.group_invites (group_id, created_by, member_id, token_hash) values
  ((select v from _ids where k = 'g2'), 'c3333333-3333-4333-8333-333333333333',
   (select id from public.group_members where display_name = 'Guest Q' and group_id = (select v from _ids where k = 'g2')),
   sha256('tok-q'::bytea));
delete from auth.users where id = 'c3333333-3333-4333-8333-333333333333';
select ok((select ended_on is not null from public.recurring_expenses where id = (select v from _ids where k = 'rep_c')),
  'deleting an account stops the repeats that person was in');
select ok((select revoked_at is not null from public.group_invites where token_hash = sha256('tok-q'::bytea)),
  'deleting an account stops the links that person made');
select is((select role from public.group_members where group_id = (select v from _ids where k = 'g2') and display_name = 'D'),
  'owner', 'when the only owner deletes their account, the next person becomes owner');
delete from auth.users where id = 'd4444444-4444-4444-8444-444444444444';
select is((select count(*)::int from public.groups where id = (select v from _ids where k = 'g2')), 0,
  'a group nobody can sign in to any more is deleted');

select * from finish();
rollback;
