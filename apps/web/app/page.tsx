import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type Account, type Profile } from "@/lib/api";
import { brand } from "@/lib/brand";
import { getSignedIn } from "@/lib/supabase/server";

// Milestone 0 home: proves login -> API -> database (row-level security) end to end.
// The Runway replaces this screen in M2.
export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-xl flex-1 flex-col gap-6 px-4 py-8">
      <header className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-bold">{brand.name}</h1>
        <form action="/auth/signout" method="post">
          <button type="submit" className="underline underline-offset-4">
            Sign out
          </button>
        </form>
      </header>
      <Suspense fallback={<p role="status">Loading your accounts...</p>}>
        <SignedInHome />
      </Suspense>
    </main>
  );
}

const TYPE_LABEL: Record<Account["type"], string> = {
  checking: "Checking",
  savings: "Savings",
  cash: "Cash",
  credit_card: "Credit card",
  loan: "Loan",
};

async function SignedInHome() {
  const session = await getSignedIn();
  if (!session) redirect("/login");

  let profile: Profile;
  let accounts: Account[];
  try {
    [profile, accounts] = await Promise.all([
      apiGet<Profile>("/me", session.accessToken),
      apiGet<Account[]>("/accounts", session.accessToken),
    ]);
  } catch (error) {
    const message = error instanceof ApiError ? error.message : "Something went wrong.";
    return (
      <section role="alert" className="rounded-md border-2 border-trouble p-4">
        <h2 className="font-bold">Couldn&apos;t load your accounts</h2>
        <p>{message}</p>
      </section>
    );
  }

  return (
    <section aria-labelledby="accounts-heading" className="flex flex-col gap-4">
      <p>
        Signed in as <strong data-testid="signed-in-email">{profile.email ?? session.email}</strong>
        {profile.home_currency ? ` · ${profile.home_currency}` : ""}
        {profile.time_zone ? ` · ${profile.time_zone}` : ""}
      </p>
      <h2 id="accounts-heading" className="text-xl font-bold">
        Your accounts
      </h2>
      {accounts.length === 0 ? (
        <p>No accounts yet. Adding accounts arrives with the Runway in the next milestone.</p>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="accounts">
          {accounts.map((account) => (
            <li key={account.id} className="flex justify-between rounded-md bg-card px-4 py-3">
              <span>{account.name}</span>
              <span className="font-mono">
                {TYPE_LABEL[account.type]} · {account.currency}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
