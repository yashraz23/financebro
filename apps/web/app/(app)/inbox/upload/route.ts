// Sends a prepared screenshot to the API with the signed-in user's token (SPEC §7.1).
// A Route Handler rather than a Server Action: the body is a raw JPEG (no multipart, no file name)
// and Server Actions cap bodies at 1 MB. Unlike Server Actions, Route Handlers get no built-in
// cross-site protection, so this checks the Origin itself; an image Content-Type also can't be
// sent cross-site without a CORS preflight, which this route never answers.
import { NextResponse } from "next/server";
import { WAKING } from "@/lib/api";
import { apiUrl } from "@/lib/env";
import { getSignedIn } from "@/lib/supabase/server";

const IMAGE_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
const MAX_BYTES = 4_000_000; // the browser keeps uploads under 3.5 MB; hosting refuses over 4.5 MB
const fail = (status: number, detail: string) => NextResponse.json({ detail }, { status });

export async function POST(request: Request) {
  const self = new URL(request.url);
  if (request.headers.get("origin") !== self.origin) return fail(403, "That request didn't come from this app.");
  const type = (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  if (!IMAGE_TYPES.has(type)) return fail(415, "Send a PNG, JPEG or WebP image.");
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_BYTES) return fail(413, "That image is too big to send.");

  const session = await getSignedIn();
  if (!session) return fail(401, "Your session has ended. Sign in again.");
  const body = await request.arrayBuffer();
  if (body.byteLength > MAX_BYTES) return fail(413, "That image is too big to send.");

  const force = self.searchParams.get("force") === "1" ? "?force=true" : "";
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/uploads${force}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${session.accessToken}`, "Content-Type": type },
      body,
      cache: "no-store",
      // A sleeping free API takes about a minute to wake, then the read takes up to ~45 s.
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
