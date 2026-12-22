-- Screenshot inbox (SPEC §7.1, §6) and AI usage (SPEC §4 cost guard). DECISIONS D-017.
--
-- uploads        one row per screenshot: its fingerprint (for "already added"), status and the
--                time its image must be gone by. Kept after the image is deleted.
-- upload_images  the cleaned JPEG itself (no metadata survives cleaning). Deleted when the user
--                confirms or discards everything read from it, when a read fails, or by pg_cron
--                after 24 hours. Kept in Postgres rather than Storage: the sweep is one SQL
--                statement with no API, key or HTTP call involved (Storage blocks direct deletes
--                from storage.objects), and it stays inside the one tested isolation model.
-- llm_usage      tokens and cost of every model call. Users can read and add their own rows but
--                never change or delete them, so an allowance can't be reset.

create table public.uploads (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  image_sha256 text not null check (image_sha256 ~ '^[0-9a-f]{64}$'),
  status text not null default 'reading'
    check (status in ('reading', 'ready', 'not_financial', 'failed', 'done')),
  -- Declined payments and payment requests seen in the image: counted, never stored (D-007).
  declined_count integer not null default 0 check (declined_count >= 0),
  request_count integer not null default 0 check (request_count >= 0),
  -- Fixed codes only: a reason never carries text from the image or the model.
  error_code text check (error_code in (
    'reader_unavailable', 'reader_failed', 'reader_timeout', 'unreadable_reply'
  )),
  width integer not null check (width between 1 and 16000),
  height integer not null check (height between 1 and 16000),
  byte_size integer not null check (byte_size between 1 and 10485760),
  reader_model text check (length(reader_model) <= 100),
  dropped integer not null default 0 check (dropped >= 0),
  delete_after timestamptz not null default now() + interval '24 hours',
  image_deleted_at timestamptz,
  -- An image can never be kept longer than 24 hours, whatever the API asks for.
  check (delete_after <= created_at + interval '24 hours'),
  unique (id, user_id)
);

create index uploads_user_hash_idx on public.uploads (user_id, image_sha256);
-- The same image can't be in flight twice: a double tap or a retry finds the first upload.
create unique index uploads_user_hash_active_idx on public.uploads (user_id, image_sha256)
  where status in ('reading', 'ready');
create index uploads_user_created_idx on public.uploads (user_id, created_at desc);
create index uploads_sweep_idx on public.uploads (delete_after) where image_deleted_at is null;

create table public.upload_images (
  upload_id uuid primary key,
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  mime text not null default 'image/jpeg' check (mime = 'image/jpeg'),
  bytes bytea not null check (octet_length(bytes) between 1 and 10485760),
  foreign key (upload_id, user_id) references public.uploads (id, user_id) on delete cascade
);

-- JPEG is already compressed: store it out of line without trying to compress it again.
alter table public.upload_images alter column bytes set storage external;

create table public.llm_usage (
  id bigint generated always as identity primary key,
  -- Kept (without the user) when an account is deleted, so the app-wide monthly cap stays honest.
  user_id uuid default auth.uid() references auth.users (id) on delete set null,
  created_at timestamptz not null default now(),
  role text not null check (role in ('coach', 'reader', 'writer', 'judge')),
  model text not null check (length(model) between 1 and 100),
  input_tokens integer not null default 0 check (input_tokens between 0 and 10000000),
  output_tokens integer not null default 0 check (output_tokens between 0 and 10000000),
  -- At most $1 a call: no single row, however it got there, can trip the app-wide cap.
  cost_micro_usd bigint not null default 0 check (cost_micro_usd between 0 and 1000000),
  ok boolean not null default true,
  provider text check (length(provider) <= 100),  -- which endpoint OpenRouter actually used
  upload_id uuid,
  foreign key (upload_id, user_id) references public.uploads (id, user_id)
    on delete set null (upload_id)
);

create index llm_usage_user_role_time_idx on public.llm_usage (user_id, role, created_at);
create index llm_usage_time_idx on public.llm_usage (created_at);

-- Proposals read from a screenshot point back at it, so confirming or discarding the last one
-- can delete the image.
alter table public.proposals add column upload_id uuid;
alter table public.proposals add constraint proposals_upload_fk
  foreign key (upload_id, user_id) references public.uploads (id, user_id)
  on delete set null (upload_id);
create index proposals_upload_idx on public.proposals (upload_id) where upload_id is not null;

-- Proposals: a lane can only create pending ones (status and applied_at take their defaults), and
-- applying one changes only its status, applied_at and payload.
revoke insert, update on table public.proposals from authenticated;
grant insert (kind, payload, payload_version, reason, source_lane, dedupe_key, upload_id)
  on table public.proposals to authenticated;
grant update (status, applied_at, payload) on table public.proposals to authenticated;

-- Apply-once in the database too (SPEC §2 rule 3): a finished proposal can't be reopened or
-- edited, so even a bug in application code can't apply it a second time.
create function public.proposals_finished_are_final() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception 'proposal % is already %', old.id, old.status using errcode = '55000';
end;
$$;

-- Only the columns that make up the decision: a foreign key setting upload_id to null when an
-- upload goes (account deletion) must still work on finished proposals.
create trigger proposals_finished_are_final
  before update of status, kind, payload, payload_version, reason, source_lane, dedupe_key,
    applied_at, user_id on public.proposals
  for each row when (old.status <> 'pending')
  execute function public.proposals_finished_are_final();

-- ---- Row-level security ----------------------------------------------------------------------

alter table public.uploads enable row level security;
alter table public.uploads force row level security;
revoke all on table public.uploads from anon, authenticated, service_role;
-- Inserts name only what the API sends; created_at, delete_after, status and the rest always take
-- their defaults. No delete (account deletion cascades) and no update of the fingerprint, size or
-- deadline.
grant select on table public.uploads to authenticated;
grant insert (image_sha256, width, height, byte_size) on table public.uploads to authenticated;
grant update (status, error_code, reader_model, dropped, declined_count, request_count,
  image_deleted_at) on table public.uploads to authenticated;
create policy uploads_select_own on public.uploads for select to authenticated
  using ((select auth.uid()) = user_id);
create policy uploads_insert_own on public.uploads for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy uploads_update_own on public.uploads for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

alter table public.upload_images enable row level security;
alter table public.upload_images force row level security;
revoke all on table public.upload_images from anon, authenticated, service_role;
grant select, delete on table public.upload_images to authenticated;
grant insert (upload_id, bytes) on table public.upload_images to authenticated;
create policy upload_images_select_own on public.upload_images for select to authenticated
  using ((select auth.uid()) = user_id);
create policy upload_images_insert_own on public.upload_images for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy upload_images_delete_own on public.upload_images for delete to authenticated
  using ((select auth.uid()) = user_id);

alter table public.llm_usage enable row level security;
alter table public.llm_usage force row level security;
revoke all on table public.llm_usage from anon, authenticated, service_role;
grant select on table public.llm_usage to authenticated;
grant insert (role, model, provider, input_tokens, output_tokens, cost_micro_usd, ok, upload_id)
  on table public.llm_usage to authenticated;
create policy llm_usage_select_own on public.llm_usage for select to authenticated
  using ((select auth.uid()) = user_id);
create policy llm_usage_insert_own on public.llm_usage for insert to authenticated
  with check ((select auth.uid()) = user_id);

-- ---- App-wide AI spend this month (SPEC §4 cost guard) ---------------------------------------
-- One number for everyone; no rows, no users. The API refuses new AI work once it reaches the cap.

create function public.llm_spend_this_month() returns bigint
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(sum(u.cost_micro_usd), 0)::bigint
  from public.llm_usage u
  where u.created_at >= (date_trunc('month', now() at time zone 'utc') at time zone 'utc');
$$;

revoke execute on function public.llm_spend_this_month() from public, anon, service_role;
grant execute on function public.llm_spend_this_month() to authenticated;

-- Bytes of screenshots not yet deleted, app-wide, so uploads pause before the free database
-- (500 MB, read-only when full) fills up and takes manual entry down with it.
create function public.stored_image_bytes() returns bigint
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(sum(u.byte_size), 0)::bigint from public.uploads u
  where u.image_deleted_at is null;
$$;

revoke execute on function public.stored_image_bytes() from public, anon, service_role;
grant execute on function public.stored_image_bytes() to authenticated;

-- ---- Images are deleted on schedule (SPEC §7.1 step 7, §12 M3) -------------------------------
-- Runs as the job owner, not as a user: nobody signed in can call it.

create function public.sweep_upload_images() returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  -- A read that never finished (the API restarted or slept mid-read) has failed.
  update public.uploads
  set status = 'failed', error_code = 'reader_timeout'
  where status = 'reading' and created_at < now() - interval '5 minutes';

  -- Up to 10 minutes early, so that with a run every 5 minutes no image outlives its 24 hours.
  delete from public.upload_images i
  using public.uploads u
  where u.id = i.upload_id
    and (u.delete_after <= now() + interval '10 minutes'
      or u.status in ('failed', 'not_financial', 'done'));
  get diagnostics removed = row_count;

  update public.uploads
  set image_deleted_at = now()
  where image_deleted_at is null
    and (delete_after <= now() + interval '10 minutes'
      or status in ('failed', 'not_financial', 'done'));

  return removed;
end;
$$;

revoke execute on function public.sweep_upload_images() from public, anon, authenticated, service_role;

create extension if not exists pg_cron with schema pg_catalog;
grant usage on schema cron to postgres;

-- Every 5 minutes. Scheduling by name replaces any earlier job with the same name, so a reset or
-- re-run never doubles it.
select cron.schedule('sweep-upload-images', '*/5 * * * *', 'select public.sweep_upload_images()');

-- pg_cron keeps a row per run forever (288 a day from the sweep alone); keep a week.
select cron.schedule(
  'cron-history-cleanup', '17 3 * * *',
  $$delete from cron.job_run_details where end_time < now() - interval '7 days'$$
);
