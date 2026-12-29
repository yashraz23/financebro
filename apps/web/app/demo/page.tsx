import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { LegalLinks } from "@/components/legal-links";
import { brand } from "@/lib/brand";
import { getSignedIn } from "@/lib/supabase/server";
import { DemoPicker } from "./picker";

export const metadata: Metadata = { title: "Try the demo" };

export default function DemoPage() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 px-4 py-10">
      <header className="flex flex-col gap-2">
        <h1 className="text-3xl font-bold">Try {brand.name} as someone else</h1>
        <p>
          Pick a made-up person and look around. No sign-up. You get your own private copy, so change anything you like;
          it&apos;s erased within a day.
        </p>
      </header>
      <Suspense fallback={<p role="status">Getting the demo ready...</p>}>
        <Picker />
      </Suspense>
      <p className="text-sm">
        Uploads, invites, email and phone notifications are off in the demo, and the Coach answers five questions. Please
        don&apos;t type in real details about yourself.
      </p>
      <LegalLinks />
    </main>
  );
}

async function Picker() {
  const session = await getSignedIn();
  if (session && !session.demo) {
    return (
      <p>
        You&apos;re signed in to your own account. Sign out from <Link href="/more" className="underline underline-offset-4">More</Link>{" "}
        first if you want to try the demo.
      </p>
    );
  }
  return <DemoPicker current={session !== null} />;
}
