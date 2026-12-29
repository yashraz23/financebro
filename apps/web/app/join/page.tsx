import type { Metadata } from "next";
import { Suspense } from "react";
import { brand } from "@/lib/brand";
import { getSignedIn } from "@/lib/supabase/server";
import { JoinView } from "./join-view";

export const metadata: Metadata = { title: "Join a group" };

// /join#<token> (SPEC §7.2 "invite by link"). The token is in the fragment, so it never reaches a
// server log; this page loads signed out too, keeps the invite, and joins after sign-in.
export default function JoinPage() {
  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center gap-6 px-4 py-10">
      <p className="text-lg font-bold">{brand.name}</p>
      <Suspense fallback={<p role="status">Loading your invite...</p>}>
        <Gate />
      </Suspense>
    </main>
  );
}

async function Gate() {
  const session = await getSignedIn();
  // A demo visitor can't join a real group: they sign in first, like anyone signed out.
  return <JoinView signedIn={session !== null && !session.demo} />;
}
