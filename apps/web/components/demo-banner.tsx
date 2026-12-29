"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { createClient } from "@/lib/supabase/client";

// Shown on every page to demo visitors (DECISIONS D-025).
export function DemoBanner() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  async function createAccount() {
    setBusy(true);
    // Only this browser's demo session: a visitor has no other.
    await createClient().auth.signOut({ scope: "local" }).catch(() => undefined);
    router.push("/login?new=1");
    router.refresh();
  }
  return (
    <aside aria-label="Demo" data-testid="demo-banner" className="flex flex-wrap items-center gap-x-4 gap-y-2 bg-sign-yellow px-4 py-3 text-sm text-asphalt">
      <p className="min-w-60 flex-1">
        <strong>Demo.</strong> This is your own copy of a made-up person. Change anything; it&apos;s erased within a day.
      </p>
      <Link href="/demo" className="underline underline-offset-4">Try someone else</Link>
      <button type="button" disabled={busy} onClick={createAccount} className="rounded-md border-2 border-asphalt px-3 py-1 font-bold">
        {busy ? "One moment..." : "Create a free account"}
      </button>
    </aside>
  );
}
