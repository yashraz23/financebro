import type { Metadata } from "next";

export const metadata: Metadata = { title: "Inbox" };

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-3 px-4 py-8">
      <h1 className="text-2xl font-bold">Inbox</h1>
      <p>Screenshot a payment and it gets logged for you. This arrives in milestone 3.</p>
    </main>
  );
}