import Link from "next/link";
import type { ReactNode } from "react";
import { brand } from "@/lib/brand";
import { LegalLinks } from "./legal-links";

export function LegalPage({ title, updated, children }: { title: string; updated: string; children: ReactNode }) {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 px-4 py-10">
      <header>
        <h1 className="text-3xl font-bold">{title}</h1>
        <p className="text-sm">Last updated {updated}</p>
      </header>
      {children}
      <LegalLinks />
      <Link href="/" className="self-start underline underline-offset-4">Back to {brand.name}</Link>
    </main>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2 [&_ul]:list-disc [&_ul]:pl-5">
      <h2 className="text-xl font-bold">{title}</h2>
      {children}
    </section>
  );
}

export function Contact() {
  return brand.supportEmail ? (
    <p>
      Write to <a href={`mailto:${brand.supportEmail}`} className="underline underline-offset-4">{brand.supportEmail}</a>.
    </p>
  ) : (
    <p>A contact address will be listed here before signup opens to everyone.</p>
  );
}
