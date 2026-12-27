"use server";

// Server actions call the API with the signed-in user's token (lib/with-session.ts checks the
// session in each one: proxy.ts doesn't cover Server Functions).
import { refresh } from "next/cache";
import { apiDelete, apiPatch, apiPost, type Runway } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

export type { ActionResult };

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
  split?: {
    group_id: string;
    split_method: "equal" | "exact" | "percent" | "shares";
    participants: { member_id: string; value: number | null }[];
  };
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
