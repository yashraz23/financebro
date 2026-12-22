// Shows the user their own screenshot next to what was read from it, while it still exists
// (it is deleted on confirm or discard, and always within 24 hours). Never cached anywhere.
import { apiUrl } from "@/lib/env";
import { getSignedIn } from "@/lib/supabase/server";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NO_STORE = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };

export async function GET(_request: Request, ctx: RouteContext<"/inbox/image/[id]">) {
  const { id } = await ctx.params;
  if (!UUID.test(id)) return new Response(null, { status: 404, headers: NO_STORE });
  const session = await getSignedIn();
  if (!session) return new Response(null, { status: 401, headers: NO_STORE });
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/uploads/${id}/image`, {
      headers: { Authorization: `Bearer ${session.accessToken}` },
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
  } catch {
    return new Response(null, { status: 503, headers: NO_STORE });
  }
  if (!res.ok) return new Response(null, { status: res.status === 404 ? 404 : 502, headers: NO_STORE });
  return new Response(res.body, { headers: { ...NO_STORE, "Content-Type": "image/jpeg" } });
}
