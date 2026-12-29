"use server";

import { ApiError, apiPost } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

export type Persona = "maya" | "devon" | "rosa" | "walt";

/** Fill this visitor's empty account. `filled`: it was already; `gone`: the login was erased. */
export async function fillDemo(persona: Persona): Promise<ActionResult<{ state: "new" | "filled" | "gone" }>> {
  return withSession(async (t) => {
    try {
      await apiPost("/demo", t, { persona });
      return { state: "new" };
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) return { state: "filled" };
      if (error instanceof ApiError && error.status === 401) return { state: "gone" };
      throw error;
    }
  });
}

/** Erase the demo a visitor just left, by its own token. The hourly sweep gets any this misses. */
export async function eraseOldDemo(token: string): Promise<void> {
  if (!isAnonymous(token)) return;
  await apiPost("/me/delete", token, { confirm: "delete everything" }).catch(() => undefined);
}

// Only a guard against erasing a real account by mistake; the API checks the token's signature.
function isAnonymous(token: string): boolean {
  try {
    const claims = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString("utf8"));
    return claims.is_anonymous === true;
  } catch {
    return false;
  }
}
