import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { Amounts } from "@/components/amounts";
import { WakingUp } from "@/components/waking-up";
import { ApiError, apiGet, type GroupList, type Profile } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { StartGroup } from "./start-group";
import { KIND_LABEL, myBalanceWords } from "./words";

export const metadata: Metadata = { title: "Splits" };

// SPEC §7.2: groups for roommates, couples, families, trips or events.
export default function SplitsPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-bold">Splits</h1>
      <Suspense fallback={<SplitsLoading />}>
        <SplitsSection />
      </Suspense>
    </main>
  );
}

function SplitsLoading() {
  return (
    <div role="status" className="flex flex-col gap-3">
      <div className="h-16 animate-pulse rounded-md bg-card" />
      <div className="h-16 animate-pulse rounded-md bg-card" />
      <p>Loading your groups...</p>
    </div>
  );
}

async function SplitsSection() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let list: GroupList;
  let profile: Profile;
  try {
    [list, profile] = await Promise.all([
      apiGet<GroupList>("/groups", session.accessToken),
      apiGet<Profile>("/me", session.accessToken),
    ]);
  } catch (error) {
    if (error instanceof ApiError && error.status === null) {
      return <WakingUp apiUrl={process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"} />;
    }
    return (
      <section role="alert" className="rounded-md border-2 border-trouble bg-card p-4">
        <h2 className="font-bold">Couldn&apos;t load your groups</h2>
        <p>{error instanceof ApiError ? error.message : "Something went wrong."} Try again in a moment.</p>
      </section>
    );
  }

  if (list.groups.length === 0) {
    return (
      <>
        <section className="flex flex-col gap-2">
          <p>
            Share costs with roommates, a partner, family or friends. Start a group, add people by name, and
            invite them with a link when you&apos;re ready. Anything you add for someone before they join is
            already there when they do.
          </p>
          <p className="text-sm">Group members see that group&apos;s shared costs only, never your accounts, bills or income.</p>
        </section>
        <StartGroup defaultName={profile.email?.split("@")[0] ?? ""} />
      </>
    );
  }

  return (
    <>
      <section aria-labelledby="totals" className="rounded-md bg-card p-4">
        <h2 id="totals" className="font-bold">Across your groups</h2>
        {list.totals.length === 0 ? (
          <p>Nothing shared yet.</p>
        ) : (
          <ul data-testid="split-totals">
            {list.totals.map((t) => (
              <li key={t.currency}>
                <Amounts text={myBalanceWords(t.net_minor, t.currency, t.open)} />
              </li>
            ))}
          </ul>
        )}
        <p className="text-sm">Each currency is kept separate; they&apos;re never added together.</p>
      </section>
      <ul className="flex flex-col gap-2" aria-label="Your groups">
        {list.groups.map((g) => (
          <li key={g.id}>
            <Link href={`/splits/${g.id}`} className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-card px-4 py-3">
              <span>
                <strong>{g.name}</strong>
                <span className="text-sm"> · {KIND_LABEL[g.kind]} · {g.seats} {g.seats === 1 ? "person" : "people"}</span>
              </span>
              <span className="flex flex-col items-end text-sm">
                {g.my_balances.length === 0 ? (
                  <span>Nothing added yet</span>
                ) : (
                  g.my_balances.map((b) => (
                    <span key={b.currency}>
                      <Amounts text={myBalanceWords(b.net_minor, b.currency, b.open)} />
                    </span>
                  ))
                )}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      <StartGroup defaultName="" collapsed />
    </>
  );
}
