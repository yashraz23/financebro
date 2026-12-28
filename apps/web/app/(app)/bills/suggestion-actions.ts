"use server";

// Suggested bills and the Google calendar link (SPEC §7.3). Each action runs as the signed-in user.
import { refresh } from "next/cache";
import { apiDeleteFor, apiPost, type CalendarImport } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

async function mutate<T>(run: (token: string) => Promise<T>): Promise<ActionResult<T>> {
  const result = await withSession(run);
  if (result.ok) refresh();
  return result;
}

export async function addSuggestedBill(id: string): Promise<ActionResult<{ bill_id: string }>> {
  return mutate((t) => apiPost<{ bill_id: string }>(`/bills/suggestions/${encodeURIComponent(id)}/confirm`, t, {}));
}

export async function notABill(id: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/bills/suggestions/${encodeURIComponent(id)}/discard`, t, {}));
}

export async function connectGoogle(url: string): Promise<ActionResult<CalendarImport>> {
  return mutate((t) => apiPost<CalendarImport>("/calendar/google", t, { url }));
}

export async function disconnectGoogle(): Promise<ActionResult<unknown>> {
  return mutate((t) => apiDeleteFor("/calendar/google", t));
}
