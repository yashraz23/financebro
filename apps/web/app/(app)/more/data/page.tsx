import type { Metadata } from "next";
import { DeleteEverything } from "./delete-everything";

export const metadata: Metadata = { title: "Your data" };

export default function YourDataPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-bold">Your data</h1>
      <section aria-labelledby="export" className="flex flex-col gap-3 rounded-md bg-card p-4">
        <h2 id="export" className="text-lg font-bold">Export my data</h2>
        <p>
          One file (JSON) with everything stored about you: balances, spending, bills, income, your groups&apos; shared
          expenses, notices, Coach chat and memories. Screenshots aren&apos;t in it; they&apos;re deleted within a day anyway.
        </p>
        <a href="/more/data/export" download className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
          Download my data
        </a>
      </section>
      <DeleteEverything />
    </main>
  );
}
