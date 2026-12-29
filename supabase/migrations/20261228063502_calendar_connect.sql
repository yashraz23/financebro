-- Calendar import (DECISIONS D-022): connecting a Google calendar reads it right away, so the
-- row is created with when it was read. Night Watch updates those columns daily (night_watch).
grant insert (last_attempt_on, last_fetched_at) on table public.calendar_sources to authenticated;
