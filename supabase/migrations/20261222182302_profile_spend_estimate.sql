-- The user's own estimate of everyday spending per day (SPEC §7.4: "With under 14 days of history,
-- ask the user for an estimate and label the forecast rough"). Minor units of the home currency.
-- Used only until there are 14 days of history; null means "not given".
alter table public.profiles
  add column daily_spend_estimate_minor bigint check (daily_spend_estimate_minor >= 0);
