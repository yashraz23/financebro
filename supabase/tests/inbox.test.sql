-- Screenshot inbox storage rules (SPEC §7.1, §12 M3 "images are deleted on schedule"; D-017).
begin;
create extension if not exists pgtap with schema extensions;
select * from no_plan();

-- The local database may already hold other people's uploads and usage (from e2e runs), so
-- app-wide figures are checked as a change from here.
create temporary table _before as
  select public.stored_image_bytes() as bytes, public.llm_spend_this_month() as spend;
grant select on _before to authenticated;

insert into auth.users (id, email, raw_app_meta_data, raw_user_meta_data) values
  ('11111111-1111-4111-8111-111111111111', 'a@inbox.test', '{}', '{}'),
  ('22222222-2222-4222-8222-222222222222', 'b@inbox.test', '{}', '{}');

-- A: one upload past its 24 hours, one fresh. B: one fresh.
insert into public.uploads (id, user_id, image_sha256, width, height, byte_size, created_at, delete_after) values
  ('a5000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', repeat('1', 64), 390, 844, 4, now() - interval '25 hours', now() - interval '1 hour'),
  ('a5000000-0000-4000-8000-000000000002', '11111111-1111-4111-8111-111111111111', repeat('2', 64), 390, 844, 4, now(), now() + interval '24 hours'),
  ('b5000000-0000-4000-8000-000000000003', '22222222-2222-4222-8222-222222222222', repeat('3', 64), 390, 844, 4, now(), now() + interval '24 hours'),
  ('b5000000-0000-4000-8000-000000000004', '22222222-2222-4222-8222-222222222222', repeat('5', 64), 390, 844, 4, now(), now() + interval '24 hours');
-- A read stuck since the API went to sleep 10 minutes ago.
insert into public.uploads (id, user_id, image_sha256, width, height, byte_size, created_at, delete_after, status) values
  ('a5000000-0000-4000-8000-000000000006', '11111111-1111-4111-8111-111111111111', repeat('6', 64), 390, 844, 4, now() - interval '10 minutes', now() + interval '23 hours', 'reading');
insert into public.upload_images (upload_id, user_id, bytes) values
  ('a5000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', '\xffd8ff01'),
  ('a5000000-0000-4000-8000-000000000002', '11111111-1111-4111-8111-111111111111', '\xffd8ff02'),
  ('b5000000-0000-4000-8000-000000000003', '22222222-2222-4222-8222-222222222222', '\xffd8ff03'),
  ('a5000000-0000-4000-8000-000000000006', '11111111-1111-4111-8111-111111111111', '\xffd8ff06');
insert into public.proposals (id, user_id, kind, payload, source_lane, dedupe_key, status, applied_at, upload_id) values
  ('a6000000-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', 'add_transaction', '{}', 'inbox', 'upload:x:0', 'applied', now(), 'a5000000-0000-4000-8000-000000000002'),
  ('a6000000-0000-4000-8000-000000000002', '11111111-1111-4111-8111-111111111111', 'add_transaction', '{}', 'inbox', 'upload:y:0', 'discarded', null, 'a5000000-0000-4000-8000-000000000001');
-- One that runs out within the next 10 minutes: the sweep takes it now, so nothing outlives 24 h.
insert into public.uploads (id, user_id, image_sha256, width, height, byte_size, created_at, delete_after) values
  ('a5000000-0000-4000-8000-000000000007', '11111111-1111-4111-8111-111111111111', repeat('7', 64), 390, 844, 4, now() - interval '23 hours 55 minutes', now() + interval '5 minutes');
insert into public.upload_images (upload_id, user_id, bytes) values
  ('a5000000-0000-4000-8000-000000000007', '11111111-1111-4111-8111-111111111111', '\xffd8ff07');
insert into public.llm_usage (user_id, role, model, cost_micro_usd, created_at) values
  ('11111111-1111-4111-8111-111111111111', 'reader', 'test/model', 1500, now()),
  ('22222222-2222-4222-8222-222222222222', 'reader', 'test/model', 2500, now()),
  ('22222222-2222-4222-8222-222222222222', 'reader', 'test/model', 999999, now() - interval '40 days');

-- ===== The schedule =====
select results_eq(
  $$ select schedule, command, active from cron.job where jobname = 'sweep-upload-images' $$,
  $$ values ('*/5 * * * *'::text, 'select public.sweep_upload_images()'::text, true) $$,
  'a pg_cron job sweeps expired screenshots every 5 minutes'
);
select is(public.stored_image_bytes() - (select bytes from _before), 24::bigint, 'stored image bytes count every user''s undeleted images');
select ok(public.sweep_upload_images() >= 3, 'the sweep deletes the expired, nearly expired and stuck images');
select results_eq(
  $$ select status, error_code from public.uploads where id = 'a5000000-0000-4000-8000-000000000006' $$,
  $$ values ('failed'::text, 'reader_timeout'::text) $$,
  'a read stuck for over 5 minutes is marked failed'
);
select results_eq(
  $$ select upload_id from public.upload_images
     where user_id in ('11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222')
     order by upload_id $$,
  $$ values ('a5000000-0000-4000-8000-000000000002'::uuid), ('b5000000-0000-4000-8000-000000000003'::uuid) $$,
  'fresh images stay until their 24 hours are up'
);
select isnt((select image_deleted_at from public.uploads where id = 'a5000000-0000-4000-8000-000000000001'), null, 'the upload records when its image went');
select is((select count(*)::int from public.uploads where user_id in ('11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222')), 6, 'upload rows (fingerprints for "already added") are kept');
select is((select count(*)::int from public.upload_images where upload_id in ('a5000000-0000-4000-8000-000000000001', 'a5000000-0000-4000-8000-000000000006', 'a5000000-0000-4000-8000-000000000007')), 0, 'the expired images stay gone');
select lives_ok('select public.sweep_upload_images()', 'running the sweep again is harmless');
select is((select count(*)::int from public.upload_images where upload_id in ('a5000000-0000-4000-8000-000000000002', 'b5000000-0000-4000-8000-000000000003')), 2, 'and still keeps the fresh ones');

select throws_ok(
  $$ insert into public.uploads (user_id, image_sha256, width, height, byte_size, delete_after)
     values ('11111111-1111-4111-8111-111111111111', repeat('4', 64), 1, 1, 1, now() + interval '25 hours') $$,
  '23514', null, 'no upload can ask to keep its image longer than 24 hours'
);

-- ===== As user A =====
set local role authenticated;
select set_config('request.jwt.claims', '{"sub":"11111111-1111-4111-8111-111111111111","role":"authenticated"}', true);

select throws_ok('select public.sweep_upload_images()', '42501', null, 'a signed-in user cannot run the sweep');
select is(has_schema_privilege('authenticated', 'cron', 'USAGE'), false, 'signed-in users have no access to the cron schema');
select throws_ok(
  $$ update public.uploads set delete_after = now() + interval '1 hour' where id = 'a5000000-0000-4000-8000-000000000002' $$,
  '42501', null, 'a user cannot move their image''s deletion deadline'
);
select throws_ok(
  $$ update public.uploads set image_sha256 = repeat('9', 64) where id = 'a5000000-0000-4000-8000-000000000002' $$,
  '42501', null, 'a user cannot change an upload''s fingerprint'
);
select throws_ok(
  $$ delete from public.uploads where id = 'a5000000-0000-4000-8000-000000000002' $$,
  '42501', null, 'uploads are never deleted by hand (account deletion cascades)'
);
select throws_ok(
  $$ update public.proposals set status = 'pending', applied_at = null where id = 'a6000000-0000-4000-8000-000000000001' $$,
  '55000', null, 'an applied proposal can never be reopened'
);
select throws_ok(
  $$ insert into public.uploads (image_sha256, width, height, byte_size)
     values (repeat('2', 64), 390, 844, 4) $$,
  '23505', null, 'the same image cannot be in flight twice'
);
select throws_ok(
  $$ insert into public.uploads (image_sha256, width, height, byte_size, created_at, delete_after)
     values (repeat('8', 64), 1, 1, 1, '2100-01-01', '2100-01-01') $$,
  '42501', null, 'a user cannot pick an upload''s dates (and so dodge the 24-hour deletion)'
);
select throws_ok(
  $$ insert into public.uploads (image_sha256, width, height, byte_size, status)
     values (repeat('8', 64), 1, 1, 1, 'done') $$,
  '42501', null, 'a user cannot pick an upload''s status'
);
select throws_ok(
  $$ insert into public.llm_usage (role, model, cost_micro_usd) values ('reader', 'x', 2000000) $$,
  '23514', null, 'no single usage row can cost more than $1'
);
select throws_ok(
  $$ insert into public.llm_usage (role, model, created_at) values ('reader', 'x', now() - interval '40 days') $$,
  '42501', null, 'a user cannot backdate usage out of this month'
);
select throws_ok(
  $$ insert into public.proposals (kind, payload, source_lane, dedupe_key, status, applied_at)
     values ('add_transaction', '{}', 'inbox', 'x:9', 'applied', now()) $$,
  '42501', null, 'a proposal can only be created pending'
);
select throws_ok(
  $$ update public.llm_usage set cost_micro_usd = 0 $$, '42501', null,
  'a user cannot rewrite their AI usage (it would reset their allowance)'
);
select throws_ok($$ delete from public.llm_usage $$, '42501', null, 'a user cannot delete their AI usage');
select throws_ok(
  $$ update public.upload_images set bytes = '\x00' $$, '42501', null, 'stored images are never edited in place'
);
select is(public.llm_spend_this_month() - (select spend from _before), 4000::bigint, 'app-wide spend counts everyone, this month only');
select throws_ok(
  $$ insert into public.upload_images (upload_id, bytes)
     values ('b5000000-0000-4000-8000-000000000004', '\xffd8ff') $$,
  '23503', null, 'A cannot attach an image to B''s upload'
);
select throws_ok(
  $$ insert into public.proposals (kind, payload, source_lane, dedupe_key, upload_id)
     values ('add_transaction', '{}', 'inbox', 'x:1', 'b5000000-0000-4000-8000-000000000003') $$,
  '23503', null, 'A cannot point a proposal at B''s upload'
);
select throws_ok(
  $$ insert into public.llm_usage (user_id, role, model) values ('22222222-2222-4222-8222-222222222222', 'reader', 'x') $$,
  '42501', null, 'A cannot log usage against B (it would use up B''s allowance)'
);

reset role;
select lives_ok(
  $$ delete from public.uploads where id = 'a5000000-0000-4000-8000-000000000002' $$,
  'deleting an upload still works when a finished proposal points at it'
);
select is((select upload_id from public.proposals where id = 'a6000000-0000-4000-8000-000000000001'), null, 'the finished proposal just loses the link');
select lives_ok(
  $$ delete from auth.users where id = '11111111-1111-4111-8111-111111111111' $$,
  'deleting an account with finished screenshot proposals works'
);

set local role anon;
select throws_ok('select public.llm_spend_this_month()', '42501', null, 'anon cannot read app spend');
select throws_ok('select * from public.upload_images', '42501', null, 'anon cannot read screenshots');

reset role;
select * from finish();
rollback;
