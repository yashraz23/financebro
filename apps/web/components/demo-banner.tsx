import Link from "next/link";

// Shown on every page to demo visitors (DECISIONS D-025). Signing in or up replaces the demo's login.
export function DemoBanner() {
  return (
    <aside aria-label="Demo" data-testid="demo-banner" className="flex flex-wrap items-center gap-x-4 gap-y-2 bg-sign-yellow px-4 py-3 text-sm text-asphalt">
      <p className="min-w-60 flex-1">
        <strong>Demo.</strong> This is your own copy of a made-up person. Change anything; it&apos;s erased within a day.
      </p>
      <Link href="/demo" className="underline underline-offset-4">Try someone else</Link>
      <Link href="/login?new=1" className="rounded-md border-2 border-asphalt px-3 py-1 font-bold">Create a free account</Link>
    </aside>
  );
}
