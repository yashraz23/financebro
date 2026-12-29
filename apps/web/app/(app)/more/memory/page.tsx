import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type Memory } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { MemoryView } from "./memory-view";

export const metadata: Metadata = { title: "What the Coach remembers" };

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-8">
      <h1 className="text-2xl font-bold">What the Coach remembers</h1>
      <p className="text-sm">
        Goals, habits and how you like to be coached. Never health details, immigration status, account numbers or
        numbers the app works out. You can change or delete anything here.
      </p>
      <Suspense fallback={<p role="status">Loading...</p>}>
        <Memories />
      </Suspense>
    </main>
  );
}

async function Memories() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let items: Memory[];
  try {
    items = await apiGet<Memory[]>("/memories", session.accessToken);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return <MemoryView items={items} />;
}
