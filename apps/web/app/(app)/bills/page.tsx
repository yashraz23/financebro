import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type Bill, type Profile } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { BillForm, BillList } from "./bill-form";

export const metadata: Metadata = { title: "Bills" };

export default function BillsPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-bold">Bills</h1>
      <Suspense fallback={<p role="status">Loading your bills...</p>}>
        <BillsSection />
      </Suspense>
    </main>
  );
}

async function BillsSection() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let bills: Bill[];
  let profile: Profile;
  try {
    [bills, profile] = await Promise.all([
      apiGet<Bill[]>("/bills", session.accessToken),
      apiGet<Profile>("/me", session.accessToken),
    ]);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  const currency = profile.home_currency ?? bills[0]?.currency ?? null;
  return (
    <>
      <BillList bills={bills} />
      {currency ? <BillForm currency={currency} /> : <p>Choose your currency first, from the Runway.</p>}
    </>
  );
}
