-- Proposals: the only thing an AI agent can write (SPEC §2 rule 3, §3).
-- An agent creates a pending proposal; the user taps Confirm; normal code applies it once.
-- Applying is: update ... set status = 'applied', applied_at = now()
--              where id = $1 and status = 'pending' returning ...
-- in the same transaction as the writes, so a second apply changes nothing.
-- dedupe_key (e.g. 'upload:<id>:<index>') stops the same lane proposing the same thing twice.

create table public.proposals (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  kind text not null check (length(kind) between 1 and 60),
  payload jsonb not null,
  payload_version integer not null default 1,
  reason text check (length(reason) <= 500),
  source_lane text not null check (source_lane in ('coach', 'inbox', 'night_watch')),
  dedupe_key text not null check (length(dedupe_key) between 1 and 200),
  status text not null default 'pending'
    check (status in ('pending', 'applied', 'discarded', 'failed', 'expired')),
  applied_at timestamptz,
  check ((status = 'applied') = (applied_at is not null)),
  unique (user_id, source_lane, dedupe_key)
);

create index proposals_user_status_idx on public.proposals (user_id, status, created_at desc);

alter table public.proposals enable row level security;
alter table public.proposals force row level security;
revoke all on table public.proposals from anon, authenticated, service_role;
grant select, insert, update, delete on table public.proposals to authenticated;
create policy proposals_select_own on public.proposals for select to authenticated
  using ((select auth.uid()) = user_id);
create policy proposals_insert_own on public.proposals for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy proposals_update_own on public.proposals for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy proposals_delete_own on public.proposals for delete to authenticated
  using ((select auth.uid()) = user_id);
