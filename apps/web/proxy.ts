// Next.js 16 renamed middleware.ts to proxy.ts. Never add a middleware.ts (CLAUDE.md).
// Refreshes the login session on every request and sends signed-out visitors to /login.
import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";
import { supabasePublishableKey, supabaseUrl } from "@/lib/env";
import { safeNext } from "@/lib/safe-next";

const PUBLIC_PATHS = ["/login", "/auth/"];
// /join must load signed out so it can keep the invite (from the link's #fragment) before sign-in.
const PUBLIC_EXACT = ["/join", "/demo", "/privacy", "/terms"];

export async function proxy(request: NextRequest) {
  let response = NextResponse.next({ request });

  const supabase = createServerClient(supabaseUrl(), supabasePublishableKey(), {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet, headers) {
        for (const { name, value } of cookiesToSet) request.cookies.set(name, value);
        response = NextResponse.next({ request });
        for (const { name, value, options } of cookiesToSet) response.cookies.set(name, value, options);
        for (const [key, value] of Object.entries(headers)) response.headers.set(key, value);
      },
    },
  });

  // Don't put code between createServerClient and getClaims: it refreshes the session.
  const { data } = await supabase.auth.getClaims();
  const signedIn = Boolean(data?.claims);
  const path = request.nextUrl.pathname;
  const isPublic = PUBLIC_EXACT.includes(path) || PUBLIC_PATHS.some((p) => path === p || path.startsWith(p));

  if (!signedIn && !isPublic) {
    const url = request.nextUrl.clone();
    const back = safeNext(path, request.nextUrl.origin);
    url.pathname = "/login";
    url.search = back ? `?next=${encodeURIComponent(back)}` : "";
    return NextResponse.redirect(url);
  }
  // Demo visitors (anonymous logins) may open /login: that's how they get a real account.
  if (signedIn && !data?.claims.is_anonymous && path === "/login") {
    const url = request.nextUrl.clone();
    url.pathname = safeNext(request.nextUrl.searchParams.get("next"), request.nextUrl.origin) ?? "/";
    url.search = "";
    return NextResponse.redirect(url);
  }
  return response;
}

export const config = {
  // sw.js must load signed out (a redirect would break registration); share-target answers with a
  // redirect of its own, so the shared image is never re-posted to /login.
  matcher: [
    "/((?!_next/static|_next/image|favicon.ico|manifest.webmanifest|sw.js|share-target|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
