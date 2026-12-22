import type { Metadata } from "next";

export const metadata: Metadata = { title: "Coach" };

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-3 px-4 py-8">
      <h1 className="text-2xl font-bold">Coach</h1>
      <p>Ask anything about your money, in plain English. This arrives in milestone 6.</p>
    </main>
  );
}