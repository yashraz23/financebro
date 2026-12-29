import Link from "next/link";

export function LegalLinks() {
  return (
    <p className="flex gap-4 text-sm">
      <Link href="/privacy" className="underline underline-offset-4">Privacy</Link>
      <Link href="/terms" className="underline underline-offset-4">Terms</Link>
    </p>
  );
}
