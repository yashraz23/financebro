import "server-only";

import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { connection } from "next/server";
import { supabasePublishableKey, supabaseUrl } from "@/lib/env";

export async function createClient() {
  const cookieStore = await cookies();
  return createServerClient(supabaseUrl(), supabasePublishableKey(), {
    cookies: {
      getAll() {
        return cookieStore.getAll();
      },
      setAll(cookiesToSet) {
        try {
          for (const { name, value, options } of cookiesToSet) cookieStore.set(name, value, options);
        } catch {
          // Called from a Server Component, which can't set cookies. proxy.ts refreshes the session.
        }
      },
    },
  });
}

/** The verified signed-in user and their access token, or null. */
export async function getSignedIn(): Promise<{ email: string | null; accessToken: string; demo: boolean } | null> {
  // A session check is always request-time work: token expiry compares against the clock, which
  // Cache Components refuses during prerendering (next/dist/docs/messages/blocking-prerender-current-time).
  await connection();
  const supabase = await createClient();
  // getClaims verifies the token signature against the project's keys; getSession alone doesn't.
  const { data, error } = await supabase.auth.getClaims();
  if (error || !data?.claims) return null;
  const { data: sessionData } = await supabase.auth.getSession();
  const accessToken = sessionData.session?.access_token;
  if (!accessToken) return null;
  const email = typeof data.claims.email === "string" ? data.claims.email : null;
  // An anonymous login is a demo visitor (DECISIONS D-025).
  return { email, accessToken, demo: data.claims.is_anonymous === true };
}
