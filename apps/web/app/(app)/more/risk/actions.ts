"use server";

import { apiPost, type ScamCheck } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

export async function checkMessage(text: string): Promise<ActionResult<ScamCheck>> {
  return withSession((t) => apiPost<ScamCheck>("/risk/scam-check", t, { text }));
}
