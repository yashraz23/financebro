import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type TaxPage } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";

export const metadata: Metadata = { title: "Taxes" };

// SPEC §7.6: general information with an IRS link and tax year on every claim.
export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-8">
      <h1 className="text-2xl font-bold">Taxes</h1>
      <p className="rounded-md border-2 border-current px-4 py-3 text-sm font-bold" data-testid="tax-note">
        General information, not tax advice. Check with a tax professional for your situation.
      </p>
      <Suspense fallback={<p role="status">Loading...</p>}>
        <Taxes />
      </Suspense>
    </main>
  );
}

async function Taxes() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let page: TaxPage;
  try {
    page = await apiGet<TaxPage>("/taxes", session.accessToken);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return (
    <div className="flex flex-col gap-6">
      <p className="text-sm">{page.scope}</p>
      {page.sections.map((section) => (
        <section key={section.title} className="flex flex-col gap-2">
          <h2 className="text-lg font-bold">{section.title}</h2>
          <ul className="flex flex-col gap-2" data-testid="tax-items">
            {section.items.map((item) => (
              <li key={item.url + item.text} className="rounded-md bg-card px-4 py-3 text-sm">
                <p>{item.text}</p>
                <p className="text-xs">
                  Source:{" "}
                  <a href={item.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">{item.source}</a>
                  {item.tax_year ? `, tax year ${item.tax_year}` : ""}
                </p>
              </li>
            ))}
          </ul>
        </section>
      ))}
      <Link href="/coach" className="self-start rounded-md bg-sign-yellow px-4 py-2 font-bold text-asphalt">Ask the Coach a tax question</Link>
    </div>
  );
}
