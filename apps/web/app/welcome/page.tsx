import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { brand } from "@/lib/brand";
import { getSignedIn } from "@/lib/supabase/server";
import { Wizard } from "./wizard";

export const metadata: Metadata = { title: "Welcome" };

// SPEC §7.0: a useful Runway in under two minutes, typing as little as possible.
export default function WelcomePage() {
  return (
    <main className="mx-auto flex w-full max-w-lg flex-1 flex-col gap-6 px-4 py-8">
      <h1 className="text-3xl font-bold">Welcome to {brand.name}</h1>
      <Suspense fallback={<p role="status">Loading...</p>}>
        <Gate />
      </Suspense>
    </main>
  );
}

async function Gate() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  return <Wizard />;
}
