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
};
