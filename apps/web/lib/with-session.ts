import "server-only";

import { ApiError } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";

export type ActionResult<T = null> = { ok: true; data: T } | { ok: false; error: string };

// Server actions call the API with the signed-in user's token. proxy.ts doesn't cover Server
// Functions, so each one checks the session itself (Next.js 16 docs).
export async function withSession<T>(run: (token: string) => Promise<T>): Promise<ActionResult<T>> {
  const session = await getSignedIn();
  if (!session) return { ok: false, error: "Your session has ended. Sign in again." };
  try {
    return { ok: true, data: await run(session.accessToken) };
  } catch (error) {
    return { ok: false, error: error instanceof ApiError ? error.message : "Something went wrong." };
  }
}
