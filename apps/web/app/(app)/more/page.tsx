import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { LegalLinks } from "@/components/legal-links";
import { SignOutForm } from "@/components/sign-out-form";
import { ApiError, apiGet, type Account, type Profile } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { AccountForm } from "./account-form";

export const metadata: Metadata = { title: "More" };

const TYPE_LABEL: Record<Account["type"], string> = {
  checking: "Checking",
  savings: "Savings",
  cash: "Cash",
  credit_card: "Credit card",
  loan: "Loan",
};

export default function MorePage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-bold">More</h1>
      <nav aria-label="More" className="grid gap-2 sm:grid-cols-2">
        <Link href="/add" className="rounded-md bg-card px-4 py-3 font-bold">Add spending or income</Link>
        <Link href="/bills" className="rounded-md bg-card px-4 py-3 font-bold">Bills</Link>
        <Link href="/inbox" className="rounded-md bg-card px-4 py-3 font-bold">Screenshot inbox</Link>
        <Link href="/more/notifications" className="rounded-md bg-card px-4 py-3 font-bold">Notifications and reminders</Link>
        <Link href="/more/taxes" className="rounded-md bg-card px-4 py-3 font-bold">Taxes</Link>
        <Link href="/more/risk" className="rounded-md bg-card px-4 py-3 font-bold">Risk checks</Link>
        <Link href="/more/memory" className="rounded-md bg-card px-4 py-3 font-bold">What the Coach remembers</Link>
        <Link href="/more/data" className="rounded-md bg-card px-4 py-3 font-bold">Export or delete my data</Link>
      </nav>
      <Suspense fallback={<p role="status">Loading your accounts...</p>}>
        <Accounts />
      </Suspense>
      <LegalLinks />
    </main>
  );
}

async function Accounts() {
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
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return (
    <section aria-labelledby="accounts-heading" className="flex flex-col gap-3">
      <p>
        Signed in as <strong data-testid="signed-in-email">{profile.email ?? session.email ?? "a demo visitor"}</strong>
        {profile.home_currency ? ` · ${profile.home_currency}` : ""}
        {profile.time_zone ? ` · ${profile.time_zone}` : ""}
      </p>
      <h2 id="accounts-heading" className="text-xl font-bold">
        Your accounts
      </h2>
      {accounts.length === 0 ? (
        <p>No accounts yet. <Link href="/welcome" className="underline underline-offset-4">Add your balance</Link></p>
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
      <AccountForm homeCurrency={profile.home_currency} />
      <SignOutForm />
    </section>
  );
}
