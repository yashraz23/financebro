"use server";

// Server actions call the API with the signed-in user's token. proxy.ts doesn't cover Server
// Functions, so each one checks the session itself (Next.js 16 docs).
import { refresh } from "next/cache";
import { ApiError, apiDelete, apiPatch, apiPost, type Runway } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";

export type ActionResult<T = null> = { ok: true; data: T } | { ok: false; error: string };

async function withSession<T>(run: (token: string) => Promise<T>): Promise<ActionResult<T>> {
  const session = await getSignedIn();
  if (!session) return { ok: false, error: "Your session has ended. Sign in again." };
  try {
    return { ok: true, data: await run(session.accessToken) };
  } catch (error) {
    return { ok: false, error: error instanceof ApiError ? error.message : "Something went wrong." };
  }
}

export async function whatIf(amountMinor: number, date: string): Promise<ActionResult<Runway>> {
  return withSession((token) => apiPost<Runway>("/runway/what-if", token, { amount_minor: amountMinor, date }));
}

export async function addTransaction(input: {
  account_id: string;
  kind: "purchase" | "refund" | "income";
  amount_minor: number;
  merchant: string | null;
  occurred_on: string | null;
}): Promise<ActionResult<{ id: string }>> {
  const result = await withSession((token) => apiPost<{ id: string }>("/transactions", token, input));
  if (result.ok) refresh();
  return result;
}

export async function addBill(input: {
  name: string;
  amount_minor: number | null;
  due_on: string;
  repeat: "once" | "weekly" | "biweekly" | "monthly" | "yearly";
  type: string;
}): Promise<ActionResult<{ id: string }>> {
  const result = await withSession((token) => apiPost<{ id: string }>("/bills", token, input));
  if (result.ok) refresh();
  return result;
}

export type PaidResult = { status: string; next_due_on: string; transaction_id: string | null };

export async function markBillPaid(
  billId: string,
  dueOn: string,
  recordPayment = true, // false when the payment is already in the ledger (typed or from a screenshot)
): Promise<ActionResult<PaidResult>> {
  const result = await withSession((token) =>
    apiPost<PaidResult>(`/bills/${encodeURIComponent(billId)}/paid`, token, {
      due_on: dueOn,
      record_payment: recordPayment,
    }),
  );
  if (result.ok) refresh();
  return result;
}

export async function removeBill(billId: string): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiDelete(`/bills/${encodeURIComponent(billId)}`, token);
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function correctBalance(accountId: string, amountMinor: number): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiPost(`/accounts/${encodeURIComponent(accountId)}/balance`, token, { amount_minor: amountMinor });
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function updateEstimate(dailySpendMinor: number): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiPatch("/me", token, { daily_spend_estimate_minor: dailySpendMinor });
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function onboard(input: Record<string, unknown>): Promise<ActionResult<null>> {
  return withSession(async (token) => {
    await apiPost("/onboarding", token, input);
    return null;
  });
}

// ---- Inbox (SPEC §7.1): the user confirms, normal code applies each proposal once ----------

export type ConfirmInput = {
  account_id: string;
  kind?: "purchase" | "refund" | "transfer_in" | "transfer_out";
  amount_minor?: number;
  merchant?: string;
  occurred_on?: string;
  replace_hold_id?: string;
  pays_bill_id?: string;
  pays_bill_due_on?: string;
};

export async function confirmProposal(
  id: string,
  input: ConfirmInput,
): Promise<ActionResult<{ transaction_id: string }>> {
  const result = await withSession((token) =>
    apiPost<{ transaction_id: string }>(`/proposals/${encodeURIComponent(id)}/confirm`, token, input),
  );
  if (result.ok) refresh();
  return result;
}

export async function discardProposal(id: string): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiPost(`/proposals/${encodeURIComponent(id)}/discard`, token, {});
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function discardUpload(id: string): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiPost(`/uploads/${encodeURIComponent(id)}/discard`, token, {});
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function answerHold(id: string, wentThrough: boolean): Promise<ActionResult<null>> {
  const result = await withSession(async (token) => {
    await apiPost(`/holds/${encodeURIComponent(id)}`, token, { went_through: wentThrough });
    return null;
  });
  if (result.ok) refresh();
  return result;
}

export async function addAccount(input: {
  name: string;
  type: "checking" | "savings" | "cash" | "credit_card";
  currency: string;
}): Promise<ActionResult<{ id: string }>> {
  const result = await withSession((token) => apiPost<{ id: string }>("/accounts", token, input));
  if (result.ok) refresh();
  return result;
}
