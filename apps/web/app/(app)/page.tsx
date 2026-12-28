import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { RunwayView } from "@/components/runway/runway-view";
import { WakingUp } from "@/components/waking-up";
import { ApiError, apiGet, type Account, type Alert, type Profile, type Runway } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";

export const metadata: Metadata = { title: "Runway" };

// The home screen (SPEC §8): the next 35 days. Everything that reads the session streams in behind
// Suspense (Cache Components).
export default function RunwayPage() {
  return (
    <main className="flex flex-1 flex-col">
      <h1 className="sr-only">Runway</h1>
      <Suspense fallback={<RunwayLoading />}>
        <RunwaySection />
      </Suspense>
    </main>
  );
}

function RunwayLoading() {
  return (
    <div role="status" className="flex flex-col gap-4 px-4 py-6 md:px-8">
      <div className="h-10 w-56 animate-pulse rounded bg-card" />
      <div className="h-56 animate-pulse rounded bg-card" />
      <p>Loading your Runway...</p>
    </div>
  );
}

async function RunwaySection() {
  const session = await getSignedIn();
  if (!session) redirect("/login");

  let runway: Runway;
  let accounts: Account[];
  let profile: Profile;
  try {
    [runway, accounts, profile] = await Promise.all([
      apiGet<Runway>("/runway", session.accessToken),
      apiGet<Account[]>("/accounts", session.accessToken),
      apiGet<Profile>("/me", session.accessToken),
    ]);
  } catch (error) {
    if (error instanceof ApiError && error.status === null) {
      return (
        <div className="px-4 py-6 md:px-8">
          <WakingUp apiUrl={process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"} />
        </div>
      );
    }
    return (
      <section role="alert" className="mx-4 my-6 rounded-md border-2 border-trouble bg-card p-4 md:mx-8">
        <h2 className="font-bold">Couldn&apos;t load your Runway</h2>
        <p>{error instanceof ApiError ? error.message : "Something went wrong."} Try again in a moment.</p>
      </section>
    );
  }

  if (!runway.has_accounts && !profile.age_confirmed_at) redirect("/welcome");
  if (!runway.has_accounts) {
    return (
      <section className="flex flex-col gap-3 px-4 py-8 md:px-8">
        <h2 className="text-2xl font-bold">Your Runway starts with a balance</h2>
        <p>Tell us roughly what&apos;s in your main account, and we&apos;ll show the next 35 days.</p>
        <Link href="/welcome" className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
          Add my balance
        </Link>
      </section>
    );
  }
  // Unread notices from Night Watch (SPEC §7.3). A failure here never blocks the Runway.
  const unread = await apiGet<Alert[]>("/alerts?unread=true&limit=3", session.accessToken).catch(() => []);
  return (
    <>
      {unread.length > 0 && (
        <section aria-labelledby="notices-strip" className="mx-4 mt-4 flex flex-col gap-1 rounded-md border-2 border-sign-yellow bg-card p-3 md:mx-8" data-testid="notices-strip">
          <h2 id="notices-strip" className="font-bold">New notices</h2>
          <ul className="text-sm">
            {unread.map((a) => (
              <li key={a.id}>
                {a.status && a.status !== "clear" ? <strong className="uppercase">{a.status}: </strong> : null}
                {a.title}
              </li>
            ))}
          </ul>
          <Link href="/more/notifications" className="self-start text-sm underline underline-offset-4">See all notices</Link>
        </section>
      )}
      <RunwayView runway={runway} accounts={accounts} />
    </>
  );
}
