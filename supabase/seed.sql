-- Local only (runs on `supabase db reset`). Never used for the hosted project.
-- The API's login role gets a fixed local password; the hosted password is set by hand (M2).
alter role api_user with password 'api_user_local_only';
