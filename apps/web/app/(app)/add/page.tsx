import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type Account, type Transaction } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { getSignedIn } from "@/lib/supabase/server";
import { AddForm } from "./add-form";

export const metadata: Metadata = { title: "Add" };

export default function AddPage() {
  return (
    <main className="mx-auto flex w-full max-w-xl flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-bold">Add spending or income</h1>
      <Suspense fallback={<p role="status">Loading...</p>}>
        <AddSection />
      </Suspense>
    </main>
  );
}

async function AddSection() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let accounts: Account[];
  let recent: Transaction[];
  try {
    [accounts, recent] = await Promise.all([
      apiGet<Account[]>("/accounts", session.accessToken),
      apiGet<Transaction[]>("/transactions?limit=8", session.accessToken),
    ]);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  if (accounts.length === 0) return <p>Add your balance first, from the Runway.</p>;
  return (
    <>
      <AddForm accounts={accounts} />
      <section aria-labelledby="recent" className="flex flex-col gap-2">
        <h2 id="recent" className="text-lg font-bold">Recent</h2>
        <ul className="flex flex-col gap-1 font-mono text-sm" data-testid="recent">
          {recent.map((t) => (
            <li key={t.id} className="flex justify-between gap-2 rounded bg-card px-3 py-2">
              <span className="truncate">{t.merchant ?? t.kind}</span>
              <span>{formatMinor(t.amount_minor, t.currency, { signed: true })}</span>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
