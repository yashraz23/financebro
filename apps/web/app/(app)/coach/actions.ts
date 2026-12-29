"use server";

// Coach cards load their own numbers (SPEC §8 "Cards from the Coach"): the model only names the
// card and record ids. Each action runs as the signed-in user.
import { refresh } from "next/cache";
import {
  apiDeleteFor,
  apiGet,
  apiPatch,
  apiPost,
  type Bill,
  type BillSuggestion,
  type GroupList,
  type Runway,
  type Spending,
} from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

export async function loadRunway(): Promise<ActionResult<Runway>> {
  return withSession((t) => apiGet<Runway>("/runway", t));
}

export async function loadWhatIf(amountMinor: number, date: string): Promise<ActionResult<Runway>> {
  return withSession((t) => apiPost<Runway>("/runway/what-if", t, { amount_minor: amountMinor, date }));
}

export async function loadSpending(days: number): Promise<ActionResult<Spending>> {
  return withSession((t) => apiGet<Spending>(`/coach/spending?days=${encodeURIComponent(String(days))}`, t));
}

export async function loadBills(): Promise<ActionResult<Bill[]>> {
  return withSession((t) => apiGet<Bill[]>("/bills", t));
}

export async function loadGroups(): Promise<ActionResult<GroupList>> {
  return withSession((t) => apiGet<GroupList>("/groups", t));
}

export async function loadSuggestions(): Promise<ActionResult<BillSuggestion[]>> {
  return withSession((t) => apiGet<BillSuggestion[]>("/bills/suggestions", t));
}

export async function clearChat(): Promise<ActionResult<unknown>> {
  const r = await withSession((t) => apiDeleteFor("/coach/messages", t));
  if (r.ok) refresh();
  return r;
}

export async function addMemory(key: string, value: string): Promise<ActionResult<unknown>> {
  const r = await withSession((t) => apiPost("/memories", t, { key, value }));
  if (r.ok) refresh();
  return r;
}

export async function changeMemory(id: string, value: string): Promise<ActionResult<unknown>> {
  const r = await withSession((t) => apiPatch(`/memories/${encodeURIComponent(id)}`, t, { value }));
  if (r.ok) refresh();
  return r;
}

export async function deleteMemory(id: string): Promise<ActionResult<unknown>> {
  const r = await withSession((t) => apiDeleteFor(`/memories/${encodeURIComponent(id)}`, t));
  if (r.ok) refresh();
  return r;
}
