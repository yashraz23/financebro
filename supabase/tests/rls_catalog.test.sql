-- Catalog-wide isolation rules (SPEC §2 rule 6, §9; docs/DECISIONS.md D-005).
-- Every table any future migration adds to public must pass these, or CI fails.
begin;
create extension if not exists pgtap with schema extensions;
select * from no_plan();

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and not (c.relrowsecurity and c.relforcerowsecurity) $$,
  'every public table has row-level security enabled and forced'
);

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and not exists (select 1 from pg_policies p
                       where p.schemaname = 'public' and p.tablename = c.relname) $$,
  'every public table has at least one policy'
);

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p', 'v', 'm')
       and has_table_privilege('anon', c.oid,
             'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER') $$,
  'anon has no privilege of any kind on public tables or views'
);

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and has_table_privilege('authenticated', c.oid, 'TRUNCATE, REFERENCES, TRIGGER') $$,
  'authenticated cannot TRUNCATE (which ignores RLS), REFERENCE or add triggers'
);

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and has_table_privilege('service_role', c.oid,
             'SELECT, INSERT, UPDATE, DELETE, TRUNCATE') $$,
  'service_role (the secret key) has no direct table access'
);

select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and not exists (
         select 1 from pg_attribute a
         where a.attrelid = c.oid and a.attname in ('user_id', 'group_id') and not a.attisdropped
       )
       -- app-wide, about nobody signed in: no one can read or write them (checked below)
       and c.relname not in ('groups', 'app_settings', 'waitlist') $$,
  'every table except groups (and the two app-wide ones) has a user_id or group_id owner column'
);

-- api_user: logs in, owns nothing, never bypasses row-level security.
select is(
  (select rolinherit from pg_roles where rolname = 'api_user'), false, 'api_user is NOINHERIT'
);
select is(
  (select rolbypassrls or rolsuper from pg_roles where rolname = 'api_user'), false,
  'api_user cannot bypass row-level security'
);
select is_empty(
  $$ select c.relname from pg_class c join pg_roles r on r.oid = c.relowner
     where r.rolname = 'api_user' $$,
  'api_user owns no tables'
);
select is(
  (select array_agg(b.rolname::text order by b.rolname)
     from pg_auth_members m
     join pg_roles b on b.oid = m.roleid
     join pg_roles r on r.oid = m.member
    where r.rolname = 'api_user'),
  array['authenticated', 'night_watch'],
  'api_user is a member of authenticated and the Night Watch job role only'
);
select is(
  (select rolcanlogin or rolbypassrls or rolsuper from pg_roles where rolname = 'night_watch'), false,
  'night_watch cannot log in or bypass row-level security'
);
select is_empty(
  $$ select c.relname from pg_class c
     where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
       and c.relname not in ('alerts', 'alert_state', 'night_watch_runs', 'push_days',
                             'push_subscriptions', 'calendar_sources')
       and (has_table_privilege('night_watch', c.oid, 'INSERT, UPDATE, DELETE')
            and not has_table_privilege('authenticated', c.oid, 'INSERT, UPDATE, DELETE')) $$,
  'night_watch writes nothing a signed-in user cannot, outside its own tables'
);
-- The job's functions: a signed-in user can't read anyone's address or list who is due.
select is(
  array[has_function_privilege('authenticated', 'public.notification_email()', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.night_watch_candidates()', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.sweep_night_watch()', 'EXECUTE'),
        has_function_privilege('anon', 'public.claim_push_subscription(bytea[], text, text, text)', 'EXECUTE'),
        has_function_privilege('night_watch', 'public.notification_email()', 'EXECUTE'),
        has_function_privilege('api_user', 'public.night_watch_candidates()', 'EXECUTE')],
  array[false, false, false, false, true, true],
  'Night Watch functions run only for the role that needs them'
);

-- Launch (D-025): who may run what. A signed-in user can fill a demo (it refuses real accounts)
-- and delete themselves; only the API's login role asks about signups; only Supabase Auth runs
-- the signup check; nobody but cron sweeps.
select is(
  array[has_function_privilege('authenticated', 'public.delete_my_account()', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.load_demo(jsonb, jsonb)', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.signup_status(bigint)', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.join_waitlist(text)', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.before_user_created(jsonb)', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.sweep_demos()', 'EXECUTE'),
        has_function_privilege('authenticated', 'public.demo_stays_demo()', 'EXECUTE'),
        has_function_privilege('supabase_auth_admin', 'public.before_user_created(jsonb)', 'EXECUTE'),
        has_function_privilege('api_user', 'public.signup_status(bigint)', 'EXECUTE')],
  array[true, true, false, false, false, false, false, true, true],
  'launch functions run only for the role that needs them'
);
select ok(
  not has_table_privilege('authenticated', 'public.waitlist', 'SELECT, INSERT, UPDATE, DELETE')
  and not has_table_privilege('authenticated', 'public.app_settings', 'SELECT, INSERT, UPDATE, DELETE')
  and not has_table_privilege('api_user', 'public.waitlist', 'SELECT'),
  'nobody can read the waitlist or the settings through the API'
);

-- SECURITY DEFINER functions pin search_path and are not callable by anon.
select is_empty(
  $$ select p.proname from pg_proc p
     where p.pronamespace = 'public'::regnamespace and p.prosecdef
       and not exists (select 1 from unnest(coalesce(p.proconfig, '{}')) cfg
                       where cfg like 'search_path=%') $$,
  'every SECURITY DEFINER function in public sets search_path'
);
select is_empty(
  $$ select p.proname from pg_proc p
     where p.pronamespace = 'public'::regnamespace and p.prosecdef
       and has_function_privilege('anon', p.oid, 'EXECUTE') $$,
  'anon cannot execute any SECURITY DEFINER function'
);

select is_empty(
  $$ select p.proname from pg_proc p
     where p.pronamespace = 'public'::regnamespace and p.prosecdef
       and has_function_privilege('service_role', p.oid, 'EXECUTE') $$,
  'the secret key cannot execute any SECURITY DEFINER function'
);
-- They rely on their owner bypassing row-level security (tables force it). Check this on the
-- hosted project too (docs/DEPLOY.md).
select is_empty(
  $$ select p.proname from pg_proc p join pg_roles r on r.oid = p.proowner
     where p.pronamespace = 'public'::regnamespace and p.prosecdef
       and not (r.rolbypassrls or r.rolsuper) $$,
  'every SECURITY DEFINER function is owned by a role that bypasses row-level security'
);
-- Trigger functions and internal helpers are not callable by signed-in users at all.
select is_empty(
  $$ select p.proname from pg_proc p
     where p.pronamespace = 'public'::regnamespace and p.prosecdef
       and p.prorettype = 'trigger'::regtype
       and has_function_privilege('authenticated', p.oid, 'EXECUTE') $$,
  'signed-in users cannot call trigger functions directly'
);
select ok(
  not has_function_privilege('authenticated', 'public.purge_group(uuid)', 'EXECUTE')
  and not has_function_privilege('authenticated', 'public.write_activity(uuid, uuid, text, jsonb, uuid, uuid, uuid, uuid)', 'EXECUTE'),
  'signed-in users cannot purge a group or write history directly'
);

-- pgvector is available for later milestones.
select lives_ok($$ select '[1,2,3]'::extensions.vector $$, 'pgvector is installed');

select * from finish();
rollback;
