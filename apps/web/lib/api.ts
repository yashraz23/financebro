import "server-only";

import { apiUrl } from "@/lib/env";

export type Status = "clear" | "tight" | "trouble";

export type Profile = {
  user_id: string;
  email: string | null;
  country: string | null;
  home_currency: string | null;
  time_zone: string | null;
  buffer_minor: number;
  age_confirmed_at: string | null;
};

export type Account = {
  id: string;
  name: string;
  type: "checking" | "savings" | "cash" | "credit_card" | "loan";
  currency: string;
};

export type Departure = {
  day: number;
  date: string;
  bill_id: string;
  name: string;
  type: string;
  amount_minor: number;
  estimate: boolean;
  overdue: boolean;
  status: Status;
};

export type Arrival = {
  day: number;
  date: string;
  income_id: string;
  name: string;
  amount_minor: number;
  reliable: boolean;
};

export type Line = {
  status: Status;
  expected: number[];
  cautious: number[];
  low: { day: number; date: string; amount_minor: number };
  amount_to_keep_buffer_minor: number;
  first_below: { zero: When | null; buffer: When | null; cautious_zero: When | null };
  departures: Departure[];
};

export type When = { day: number; date: string };

export type Runway = Line & {
  today: string;
  days: number;
  currency: string | null;
  balance_minor: number;
  balance_updated_at: string | null;
  balance_updated_on: string | null;
  has_accounts: boolean;
  daily_spend_minor: number;
  cautious_daily_spend_minor: number;
  rough: boolean;
  buffer_minor: number;
  arrivals: Arrival[];
  unknown_amounts: { kind: string; id: string; name: string }[];
  other_currency: { kind: string; id: string; name: string }[];
  paid_from_other_accounts: { kind: string; id: string; name: string }[];
  excluded_accounts: { id: string; name: string; currency: string }[];
  what_if?: Line & { amount_minor: number };
};

export type Bill = {
  id: string;
  name: string;
  type: string;
  amount_minor: number | null;
  currency: string;
  next_due_on: string;
  repeat_rule: { freq: string } | null;
};

export type CoachCard =
  | { type: "ForecastCard"; what_if?: { amount_minor: number; date: string } }
  | { type: "SpendingCard"; days: number }
  | { type: "BillCard"; ids: string[] }
  | { type: "SplitCard"; ids: string[] }
  | { type: "ProposalCard"; ids: string[] }
  | { type: "SourceCard"; sources: { url: string; title: string; tax_year: number | null }[] };

export type TaxItem = { text: string; url: string; tax_year: number | null; source: string };
export type TaxPage = { note: string; scope: string; sections: { title: string; items: TaxItem[] }[] };
export type RiskCheck = { id: string; name: string; status: "ok" | "flag" | "unknown"; reason: string; rule: string };
export type ScamCheck = { warning_signs: string[]; summary: string; advice: string };

export type ChatMessage = { id: string; role: "user" | "assistant"; content: string; cards: CoachCard[]; created_at: string };

export type Spending = {
  days: number;
  totals: { currency: string; spent_minor: number }[];
  by_category: { category: string; currency: string; spent_minor: number; count: number }[];
};

export type Memory = { id: string; key: string; value: string; updated_at: string };

export type BillSuggestion = {
  id: string;
  source: "calendar" | "repeat" | "coach";
  name: string;
  amount_minor: number | null;
  currency: string | null;
  due_on: string;
  repeat: "once" | "weekly" | "biweekly" | "monthly" | "yearly";
  type: string;
  times_seen: number | null;
};

export type CalendarStatus = {
  google: { label: string; connected_at: string; last_checked_at: string | null; problem: string | null } | null;
};

export type CalendarImport = { events: number; checked: number; suggested: number };

export type Transaction = {
  id: string;
  account_name: string;
  amount_minor: number;
  currency: string;
  kind: string;
  merchant: string | null;
  occurred_at: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
  }
}

export const WAKING = "We couldn't reach the server. It may be waking up; try again in a minute.";
const READ_TIMEOUT_MS = 8000;
// A sleeping free-tier API holds requests while it starts, or answers 502-504 (SPEC §11).
const WAKING_STATUSES = new Set([502, 503, 504]);

async function call<T>(method: string, path: string, accessToken: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}${path}`, {
      method,
      signal: method === "GET" ? AbortSignal.timeout(READ_TIMEOUT_MS) : undefined,
      headers: {
        Authorization: `Bearer ${accessToken}`,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(WAKING, null);
  }
  if (WAKING_STATUSES.has(res.status)) throw new ApiError(WAKING, null);
  if (!res.ok) {
    let detail = `The server answered ${res.status}.`;
    try {
      const payload = (await res.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
      // Validation errors come as a list; show the first message in plain words.
      const first = Array.isArray(payload.detail) ? (payload.detail[0] as { msg?: unknown } | undefined) : undefined;
      if (typeof first?.msg === "string") detail = first.msg.replace(/^Value error, /, "");
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(detail, res.status);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

/** The API, not this app, decides what the user can see (row-level security). */
export const apiGet = <T>(path: string, token: string) => call<T>("GET", path, token);
export const apiPost = <T>(path: string, token: string, body: unknown) => call<T>("POST", path, token, body);
export const apiDelete = (path: string, token: string) => call<void>("DELETE", path, token);
export const apiDeleteFor = <T>(path: string, token: string) => call<T>("DELETE", path, token);
export const apiPatch = <T>(path: string, token: string, body: unknown) => call<T>("PATCH", path, token, body);

// ---- Inbox (SPEC §7.1) -------------------------------------------------------------------------

export type ProposalKind = "purchase" | "refund" | "transfer_in" | "transfer_out";

export type Seen = {
  id: string;
  source: "transaction" | "proposal";
  account_id: string | null;
  amount_minor: number;
  currency: string;
  merchant: string | null;
  date: string;
};

export type InboxProposal = {
  id: string;
  kind: ProposalKind;
  pending: boolean;
  amount_minor: number | null;
  currency: string | null;
  amount_text: string | null;
  merchant: string | null;
  occurred_on: string | null;
  suggested_date: string;
  category: string;
  unsure_about: string[];
  account_id: string | null;
  duplicates: Seen[];
  replaces_hold: Seen | null;
  pays_bill: {
    id: string;
    name: string;
    due_on: string;
    amount_minor: number | null;
    currency: string;
    preselect: boolean;
  } | null;
  split_suggestion: SplitSuggestion | null;
};

export type InboxUpload = {
  id: string;
  created_at: string;
  status: "reading" | "ready" | "not_financial" | "failed" | "done";
  error_code: string | null;
  declined_count: number;
  request_count: number;
  dropped: number;
  has_image: boolean;
  image_deleted_by: string;
  proposals: InboxProposal[];
};

export type OldHold = {
  id: string;
  amount_minor: number;
  currency: string;
  merchant: string | null;
  date: string;
  account_name: string;
};

export type Inbox = {
  allowance: { used: number; limit: number };
  accounts: Account[];
  uploads: InboxUpload[];
  old_holds: OldHold[];
  split_groups: SplitTarget[];
};

// ---- Splits (SPEC §7.2) ------------------------------------------------------------------------

export type SplitMethod = "equal" | "exact" | "percent" | "shares";
export type MemberStatus = "you" | "joined" | "guest" | "left";
export type GroupKind = "roommates" | "couple" | "family" | "trip" | "event" | "other";

export type CurrencyAmount = { currency: string; net_minor: number; open?: boolean };

export type GroupSummary = {
  id: string;
  name: string;
  kind: GroupKind;
  role: "owner" | "member";
  seats: number;
  my_balances: CurrencyAmount[];
};

export type GroupList = { groups: GroupSummary[]; totals: CurrencyAmount[] };

export type Member = {
  id: string;
  display_name: string;
  position: number;
  role: "owner" | "member";
  status: MemberStatus;
  has_open_invite: boolean;
};

export type Debt = { from_member_id: string; to_member_id: string; amount_minor: number };

export type GroupBalance = {
  currency: string;
  nets: { member_id: string; net_minor: number }[];
  debts: Debt[];
  settled: boolean; // nobody pays anybody in this view
  even: boolean; // everyone's overall balance is 0 (payments may remain with Simplify off)
};

export type Share = { member_id: string; amount_minor: number; weight: number | null };

export type GroupExpense = {
  id: string;
  description: string;
  total_minor: number;
  currency: string;
  occurred_on: string;
  payer_member_id: string;
  split_method: SplitMethod;
  shares: Share[];
  added_by_member_id: string | null;
  repeat: boolean;
  my_effect_minor: number;
  can_edit: boolean;
};

export type GroupSettlement = {
  id: string;
  from_member_id: string;
  to_member_id: string;
  amount_minor: number;
  currency: string;
  method_note: string | null;
  occurred_on: string;
  status: "recorded" | "disputed";
  disputed_by_member_id: string | null;
  recorded_by_member_id: string | null;
  can_delete: boolean;
  can_dispute: boolean;
  can_withdraw: boolean;
};

export type GroupRepeat = {
  id: string;
  description: string;
  total_minor: number;
  currency: string;
  freq: "weekly" | "biweekly" | "monthly";
  anchor_date: string;
  payer_member_id: string;
  last_posted_on: string | null;
  can_stop: boolean;
};

export type ActivityAction =
  | "group_created" | "group_renamed" | "simplify_on" | "simplify_off"
  | "member_added" | "member_joined" | "member_left" | "member_removed" | "member_renamed"
  | "member_role" | "member_deleted"
  | "expense_added" | "expense_edited" | "expense_deleted"
  | "settlement_recorded" | "settlement_disputed" | "settlement_undisputed" | "settlement_deleted"
  | "repeat_added" | "repeat_stopped" | "repeat_posted";

export type ExpenseSnapshot = {
  description: string;
  total_minor: number;
  currency: string;
  payer_member_id: string;
  split_method: SplitMethod;
  occurred_on: string;
  deleted: boolean;
  shares: Share[];
};

export type Activity = {
  id: string;
  at: string;
  action: ActivityAction;
  actor_member_id: string | null;
  expense_id: string | null;
  settlement_id: string | null;
  member_id: string | null;
  snapshot: Record<string, unknown>;
  previous: ExpenseSnapshot | null;
};

export type Group = {
  id: string;
  name: string;
  kind: GroupKind;
  simplify_debts: boolean;
  my_member_id: string;
  is_owner: boolean;
  members: Member[];
  balances: GroupBalance[];
  expenses: GroupExpense[];
  settlements: GroupSettlement[];
  repeats: GroupRepeat[];
  activity: Activity[];
  default_currency: string | null;
};

export type InvitePreview = {
  state: "ok" | "member";
  group_id: string | null;
  group_name: string | null;
  seat_name: string | null;
  inviter_name: string | null;
  member_count: number | null;
  expires_at: string | null;
  needs_age_confirmation: boolean;
};

export type SplitTarget = {
  id: string;
  name: string;
  members: { id: string; display_name: string; status: MemberStatus }[];
};

export type SplitSuggestion = {
  group_id: string;
  group_name: string;
  split_method: SplitMethod;
  participants: { member_id: string; value: number | null }[];
  because: { description: string; occurred_on: string };
};

// ---- Night Watch notices (SPEC §7.3) -----------------------------------------------------------

export type Alert = {
  id: string;
  created_at: string;
  local_date: string;
  type: "bill_due" | "bill_overdue" | "bill_checkin" | "low_balance" | "test";
  severity: "info" | "warning" | "urgent";
  status: Status | null;
  title: string;
  body: string;
  read_at: string | null;
  bill_id: string | null;
  due_on: string | null;
};

export type NotificationSettings = {
  notify_push: boolean;
  notify_email: boolean;
  notify_show_amounts: boolean;
  quiet_hours_start: string | null;
  quiet_hours_end: string | null;
  time_zone: string | null;
  push_available: boolean;
  vapid_public_key: string | null;
  email_available: boolean;
  devices: { id: string; label: string | null; created_at: string; last_ok_at: string | null }[];
};
