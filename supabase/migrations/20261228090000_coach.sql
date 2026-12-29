-- M6 Coach (SPEC §3, §7.5; DECISIONS D-023): chat history and memory.
-- Money facts live in their own tables; memory is lasting context only (goals, habits, coaching
-- style), never immigration status, health details, account numbers or numbers the app worked
-- out (checked in the API before saving). Both are the user's own and deleted with the account.

create table public.chat_messages (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  role text not null check (role in ('user', 'assistant')),
  content text not null check (length(content) <= 8000),
  -- Cards the answer showed: a type from a fixed list and record ids, never numbers (§8).
  cards jsonb not null default '[]'::jsonb check (jsonb_typeof(cards) = 'array')
);
create index chat_messages_user_time_idx on public.chat_messages (user_id, created_at desc);

create table public.memories (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  key text not null check (key ~ '^[a-z][a-z0-9_]{0,39}$'),
  value text not null check (length(value) between 1 and 300),
  unique (user_id, key)  -- saving to an existing key replaces it (§7.5)
);

alter table public.chat_messages enable row level security;
alter table public.chat_messages force row level security;
revoke all on table public.chat_messages from anon, authenticated, service_role;
grant select, delete on table public.chat_messages to authenticated;
grant insert (role, content, cards) on table public.chat_messages to authenticated;
create policy chat_messages_select_own on public.chat_messages for select to authenticated
  using ((select auth.uid()) = user_id);
create policy chat_messages_insert_own on public.chat_messages for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy chat_messages_delete_own on public.chat_messages for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.memories enable row level security;
alter table public.memories force row level security;
revoke all on table public.memories from anon, authenticated, service_role;
grant select, delete on table public.memories to authenticated;
grant insert (key, value) on table public.memories to authenticated;
grant update (value, updated_at) on table public.memories to authenticated;
create policy memories_select_own on public.memories for select to authenticated
  using ((select auth.uid()) = user_id);
create policy memories_insert_own on public.memories for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy memories_update_own on public.memories for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy memories_delete_own on public.memories for delete to authenticated
  using ((select auth.uid()) = user_id);
