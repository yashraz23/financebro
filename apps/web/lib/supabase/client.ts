"use client";

import { createBrowserClient } from "@supabase/ssr";
import { supabasePublishableKey, supabaseUrl } from "@/lib/env";

// The browser talks to Supabase only to log in and out (SPEC §6). All data goes through the API.
export function createClient() {
  return createBrowserClient(supabaseUrl(), supabasePublishableKey());
}
