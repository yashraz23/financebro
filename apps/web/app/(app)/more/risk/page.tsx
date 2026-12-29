import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type RiskCheck } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { ScamCheck } from "./scam-check";

export const metadata: Metadata = { title: "Risk checks" };

const WORD = { ok: "OK", flag: "Worth a look", unknown: "Not enough data" } as const;

// SPEC §7.7: separate checks, each with its reason. No score.
export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-8">
      <h1 className="text-2xl font-bold">Risk checks</h1>
      <p className="text-sm">Each check says why. The cutoffs are rules of thumb, not financial standards.</p>
      <Suspense fallback={<p role="status">Running your checks...</p>}>
        <Checks />
      </Suspense>
      <ScamCheck />
    </main>
  );
}

async function Checks() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let checks: RiskCheck[];
  try {
    checks = await apiGet<RiskCheck[]>("/risk", session.accessToken);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return (
    <ul className="flex flex-col gap-2" data-testid="risk-checks">
      {checks.map((c) => (
        <li key={c.id} className="flex flex-col gap-1 rounded-md bg-card px-4 py-3 text-sm">
          <p className="font-bold">
            <span className="mr-2 rounded border-2 px-1 text-xs uppercase" style={{ borderColor: c.status === "flag" ? "var(--sign-yellow)" : "currentColor" }}>{WORD[c.status]}</span>
            {c.name}
          </p>
          <p>{c.reason}</p>
          <p className="text-xs">{c.rule}</p>
        </li>
      ))}
    </ul>
  );
}
