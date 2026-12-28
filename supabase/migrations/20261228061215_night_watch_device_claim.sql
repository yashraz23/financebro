-- Night Watch follow-up (DECISIONS D-020): saving a push device.
-- 1. One person's saves run one at a time (a per-user lock after the per-device one), so
--    parallel saves can't pass the 5-device cap.
-- 2. A browser another account had saved always leaves that account, even when the caller is
--    at the cap: the hand-over is committed, and the cap is reported by returning null (the API
--    answers 409) instead of raising, which used to roll the hand-over back.
create or replace function public.claim_push_subscription(
  p_hashes bytea[], p_endpoint_enc text, p_keys_enc text, p_label text
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := (select auth.uid());
  sub_id uuid;
begin
  if uid is null then
    raise exception 'not signed in' using errcode = 'SP403';
  end if;
  if coalesce(cardinality(p_hashes), 0) not between 1 and 8 then
    raise exception 'bad device' using errcode = 'SP422';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('push:' || encode(p_hashes[1], 'hex'), 0));
  perform pg_advisory_xact_lock(hashtextextended('push-user:' || uid::text, 0));
  -- This browser now belongs to the caller: nobody else's notices go to it.
  delete from public.push_subscriptions where endpoint_hash = any(p_hashes) and user_id <> uid;
  if (select count(*) from public.push_subscriptions s
      where s.user_id = uid and s.endpoint_hash <> all(p_hashes)) >= 5 then
    return null;
  end if;
  delete from public.push_subscriptions where endpoint_hash = any(p_hashes) and user_id = uid;
  insert into public.push_subscriptions (user_id, endpoint_hash, endpoint_enc, keys_enc, device_label)
  values (uid, p_hashes[1], p_endpoint_enc, p_keys_enc, p_label)
  returning id into sub_id;
  return sub_id;
end;
$$;

revoke execute on function public.claim_push_subscription(bytea[], text, text, text)
  from public, anon, service_role;
grant execute on function public.claim_push_subscription(bytea[], text, text, text) to authenticated;
