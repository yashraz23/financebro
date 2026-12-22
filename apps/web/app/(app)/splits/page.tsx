import type { Metadata } from "next";

export const metadata: Metadata = { title: "Splits" };

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-3 px-4 py-8">
      <h1 className="text-2xl font-bold">Splits</h1>
      <p>Share costs with roommates, a partner, family or friends. This arrives in milestone 4.</p>
    </main>
  );
}