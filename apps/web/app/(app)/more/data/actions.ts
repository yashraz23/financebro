"use server";

import { apiPost } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

export async function deleteEverything(confirm: string): Promise<ActionResult<unknown>> {
  if (confirm !== "delete everything") return { ok: false, error: "Type the words exactly to confirm." };
  return withSession((t) => apiPost("/me/delete", t, { confirm }));
}
