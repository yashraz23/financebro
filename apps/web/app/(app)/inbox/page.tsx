import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { WakingUp } from "@/components/waking-up";
import { ApiError, apiGet, type Inbox } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { InboxView } from "./inbox-view";

export const metadata: Metadata = { title: "Inbox" };

// Screenshot a payment and it gets logged for you (SPEC §7.1). Nothing is saved until the user
// confirms it; the image is deleted on confirm or discard, and always within 24 hours.
export default function InboxPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-6 md:py-8">
      <h1 className="text-2xl font-bold">Inbox</h1>
      <Suspense fallback={<InboxLoading />}>
        <InboxSection />
      </Suspense>
    </main>
  );
}

function InboxLoading() {
  return (
    <div role="status" className="flex flex-col gap-3">
      <div className="h-32 animate-pulse rounded-md bg-card" />
      <p>Loading your inbox...</p>
    </div>
  );
}

async function InboxSection() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let inbox: Inbox;
  try {
    inbox = await apiGet<Inbox>("/inbox", session.accessToken);
  } catch (error) {
    if (error instanceof ApiError && error.status === null) {
      return <WakingUp apiUrl={process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"} />;
    }
    return (
      <section role="alert" className="rounded-md border-2 border-trouble bg-card p-4">
        <h2 className="font-bold">Couldn&apos;t load your inbox</h2>
        <p>{error instanceof ApiError ? error.message : "Something went wrong."} Try again in a moment.</p>
      </section>
    );
  }
  return <InboxView inbox={inbox} />;
}
