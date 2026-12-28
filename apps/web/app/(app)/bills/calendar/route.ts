// Sends an exported calendar (.ics) to the API with the signed-in user's token (SPEC §7.3).
// A Route Handler, like the screenshot upload: the body is the raw file, and Server Actions cap
// bodies at 1 MB. It checks the Origin itself; a text/calendar body also can't be sent cross-site
// without a CORS preflight, which this route never answers. The file is never kept.
import { NextResponse } from "next/server";
import { WAKING } from "@/lib/api";
import { apiUrl } from "@/lib/env";
import { getSignedIn } from "@/lib/supabase/server";

const MAX_BYTES = 1_000_000;
const fail = (status: number, detail: string) => NextResponse.json({ detail }, { status });

export async function POST(request: Request) {
  const self = new URL(request.url);
  if (request.headers.get("origin") !== self.origin) return fail(403, "That request didn't come from this app.");
  const type = (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  if (type !== "text/calendar") return fail(415, "Send a calendar file (.ics).");
  if (Number(request.headers.get("content-length") ?? "0") > MAX_BYTES) {
    return fail(413, "That calendar file is over 1 MB. Export a shorter range.");
  }
  const session = await getSignedIn();
  if (!session) return fail(401, "Your session has ended. Sign in again.");
  const body = await request.arrayBuffer();
  if (body.byteLength > MAX_BYTES) return fail(413, "That calendar file is over 1 MB. Export a shorter range.");

  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/calendar/ics`, {
      method: "POST",
      headers: { Authorization: `Bearer ${session.accessToken}`, "Content-Type": "text/calendar" },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
  } catch {
    return fail(503, WAKING);
  }
  if ([502, 503, 504].includes(res.status) && !res.headers.get("content-type")?.includes("json")) {
    return fail(503, WAKING);
  }
  const payload = await res.json().catch(() => ({ detail: `The server answered ${res.status}.` }));
  return NextResponse.json(payload, { status: res.status });
}
