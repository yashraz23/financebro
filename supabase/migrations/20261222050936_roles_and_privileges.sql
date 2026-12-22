-- Roles and default privileges (docs/DECISIONS.md D-005).
--
-- api_user is the login role the API uses for every user request. It owns nothing and is
-- NOINHERIT, so it can do nothing until it runs `set local role authenticated` inside a
-- transaction, which is what makes row-level security apply. A forgotten role switch therefore
-- fails with a permission error instead of reading every user's rows.
-- Its password is set outside migrations: supabase/seed.sql locally, by hand when hosted.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'api_user') then
    create role api_user login noinherit nosuperuser nocreatedb nocreaterole nobypassrls;
  end if;
end
$$;

grant authenticated to api_user;

-- Objects that postgres creates in public get no automatic privileges. Supabase's defaults still
-- hand anon/authenticated TRUNCATE, REFERENCES and TRIGGER on new tables, and TRUNCATE ignores
-- row-level security. Each table migration grants exactly what the app needs instead.
alter default privileges for role postgres in schema public
  revoke all on tables from anon, authenticated, service_role;
alter default privileges for role postgres in schema public
  revoke all on sequences from anon, authenticated, service_role;
alter default privileges for role postgres in schema public
  revoke execute on functions from public, anon, authenticated, service_role;

-- pgvector, for memories (M6) and the IRS library (M7).
create extension if not exists vector with schema extensions;

-- Keeps updated_at current on tables that have one.
create function public.set_updated_at() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;
