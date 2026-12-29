"use server";

import { ApiError, apiPost } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { withSession, type ActionResult } from "@/lib/with-session";

export type Persona = "maya" | "devon" | "rosa" | "walt";

/** Fill this visitor's empty account. `already` means it was filled before. */
export async function fillDemo(persona: Persona): Promise<ActionResult<{ already: boolean }>> {
  return withSession(async (t) => {
    try {
      await apiPost("/demo", t, { persona });
      return { already: false };
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) return { already: true };
      throw error;
    }
  });
}

/** Erase this demo visitor. Refuses a real account, whatever the page thought it was. */
export async function eraseDemo(): Promise<ActionResult<unknown>> {
  const session = await getSignedIn();
  if (!session?.demo) return { ok: false, error: "That isn't a demo account." };
  return withSession((t) => apiPost("/me/delete", t, { confirm: "delete everything" }));
}
