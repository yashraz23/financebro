// Passes the API's export through as a download, with the signed-in user's token.
import { WAKING } from "@/lib/api";
import { apiUrl } from "@/lib/env";
import { getSignedIn } from "@/lib/supabase/server";

const text = (status: number, message: string) => new Response(message, { status, headers: { "Content-Type": "text/plain; charset=utf-8" } });

export async function GET() {
  const session = await getSignedIn();
  if (!session) return text(401, "Your session has ended. Sign in again.");
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/me/export`, {
      headers: { Authorization: `Bearer ${session.accessToken}` },
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
  } catch {
    return text(503, WAKING);
  }
  if (!res.ok) return text(res.status, res.status === 429 ? "That's a lot of exports. Try again in an hour." : WAKING);
  return new Response(res.body, {
    headers: {
      "Content-Type": "application/json",
      "Content-Disposition": res.headers.get("content-disposition") ?? "attachment",
      "Cache-Control": "no-store",
    },
  });
}
