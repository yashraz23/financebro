// Streams a Coach answer from the API to the browser (SPEC §7.5: answers stream in).
// A Route Handler so the server-sent events pass straight through; it checks the Origin itself,
// and a JSON body can't be sent cross-site without a CORS preflight, which this never answers.
import { NextResponse } from "next/server";
import { WAKING } from "@/lib/api";
import { apiUrl } from "@/lib/env";
import { getSignedIn } from "@/lib/supabase/server";

const fail = (status: number, detail: string) => NextResponse.json({ detail }, { status });

export async function POST(request: Request) {
  const self = new URL(request.url);
  if (request.headers.get("origin") !== self.origin) return fail(403, "That request didn't come from this app.");
  if (!(request.headers.get("content-type") ?? "").startsWith("application/json")) return fail(415, "Send JSON.");
  const session = await getSignedIn();
  if (!session) return fail(401, "Your session has ended. Sign in again.");
  const body = await request.text();
  if (body.length > 10_000) return fail(413, "That message is too long.");

  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/coach/messages`, {
      method: "POST",
      headers: { Authorization: `Bearer ${session.accessToken}`, "Content-Type": "application/json" },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
  } catch {
    return fail(503, WAKING);
  }
  if (!res.ok || !res.body) {
    if ([502, 503, 504].includes(res.status) && !res.headers.get("content-type")?.includes("json")) return fail(503, WAKING);
    const payload = await res.json().catch(() => ({ detail: `The server answered ${res.status}.` }));
    return NextResponse.json(payload, { status: res.status });
  }
  return new Response(res.body, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no" },
  });
}
