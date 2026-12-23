-- Hardening for the screenshot inbox, from the end-of-M3 review (DECISIONS D-017). The inbox
-- migration (20261222201648) was merged before these landed, so they come as a new migration.

-- ---- Inserts name only what the API sends ----------------------------------------------------
-- created_at, delete_after, status and the rest always take their defaults, so a row can't dodge
-- the 24-hour deletion, backdate usage out of the month, or start life as an applied proposal,
-- even if the Data API were ever switched on.

revoke insert on table public.uploads from authenticated;
grant insert (image_sha256, width, height, byte_size) on table public.uploads to authenticated;

revoke insert on table public.upload_images from authenticated;
grant insert (upload_id, bytes) on table public.upload_images to authenticated;

revoke insert on table public.llm_usage from authenticated;
grant insert (role, model, provider, input_tokens, output_tokens, cost_micro_usd, ok, upload_id)
  on table public.llm_usage to authenticated;

-- A lane can only create pending proposals, and applying one changes only its status,
-- applied_at and payload.
revoke insert, update on table public.proposals from authenticated;
grant insert (kind, payload, payload_version, reason, source_lane, dedupe_key, upload_id)
  on table public.proposals to authenticated;
grant update (status, applied_at, payload) on table public.proposals to authenticated;

-- ---- At most $1 and 10 million tokens a call -------------------------------------------------
-- No single row, however it got there, can trip the app-wide cap. The API clamps to these.

alter table public.llm_usage
  add constraint llm_usage_cost_ceiling check (cost_micro_usd <= 1000000),
  add constraint llm_usage_tokens_ceiling check (
    input_tokens <= 10000000 and output_tokens <= 10000000
  );

-- ---- Finished proposals stay frozen, but foreign keys can still clear upload_id ------------
-- Watching only the columns that make up the decision lets `on delete set null (upload_id)` run
-- when an upload or an account is deleted.

drop trigger proposals_finished_are_final on public.proposals;
create trigger proposals_finished_are_final
  before update of status, kind, payload, payload_version, reason, source_lane, dedupe_key,
    applied_at, user_id on public.proposals
  for each row when (old.status <> 'pending')
  execute function public.proposals_finished_are_final();

-- ---- No image outlives its 24 hours ------------------------------------------------------------
-- The sweep now runs every 5 minutes and takes anything due within the next 10, so even a late
-- run can't leave an image past the time the Inbox promised.

create or replace function public.sweep_upload_images() returns integer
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

-- Scheduling by name replaces the earlier job (every 10 minutes) rather than adding a second one.
select cron.schedule('sweep-upload-images', '*/5 * * * *', 'select public.sweep_upload_images()');
