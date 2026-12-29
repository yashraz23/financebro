"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { CAPTCHA_FIRST, useCaptcha } from "@/components/captcha";
import { runAction } from "@/lib/run-action";
import { createClient } from "@/lib/supabase/client";
import { eraseDemo, fillDemo, type Persona } from "./actions";

const PEOPLE: { id: Persona; name: string; about: string; look: string }[] = [
  { id: "maya", name: "Maya", about: "A student with a part-time job and three roommates.", look: "See rent land just before payday, and who owes what." },
  { id: "devon", name: "Devon", about: "A salaried parent with a mortgage and two credit cards.", look: "See bills, childcare and card payments on one line." },
  { id: "rosa", name: "Rosa", about: "A freelancer whose income comes and goes.", look: "See possible payments kept apart from sure ones, and money set aside for tax." },
  { id: "walt", name: "Walt", about: "Retired on fixed pensions, paying in euros.", look: "See a steady month in another currency." },
];

export function DemoPicker({ current }: { current: boolean }) {
  const [busy, setBusy] = useState<Persona | null>(null);
  const [error, setError] = useState<string | null>(null);
  const captcha = useCaptcha();
  const router = useRouter();
  const enter = () => {
    router.push("/");
    router.refresh();
  };

  async function start(persona: Persona) {
    setError(null);
    const supabase = createClient();
    setBusy(persona);
    try {
      const { data } = await supabase.auth.getSession();
      if (data.session?.user.is_anonymous) {
        // A login whose data never loaded is used as is; a filled one is erased for a new start.
        const first = await runAction(() => fillDemo(persona));
        if (!first.ok) return setError(first.error);
        if (!first.data.already) return enter();
        const erased = await runAction(() => eraseDemo());
        if (!erased.ok) return setError(erased.error);
        await supabase.auth.signOut({ scope: "local" });
      }
      const captchaToken = captcha.take();
      if (captchaToken === null) return setError(CAPTCHA_FIRST);
      const { error: failed } = await supabase.auth.signInAnonymously({ options: { captchaToken } });
      if (failed) {
        return setError(
          failed.status === 429 ? "The demo is busy right now. Try again in an hour." : "The demo couldn't start. Try again in a moment.",
        );
      }
      const filled = await runAction(() => fillDemo(persona));
      if (!filled.ok) return setError(filled.error);
      enter();
    } catch {
      setError("The demo couldn't start. Check your connection and try again.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {current && (
        <p>
          You have a demo open. <Link href="/" className="underline underline-offset-4">Go back to it</Link>, or pick someone
          to start fresh (your changes in the open one are erased).
        </p>
      )}
      <ul className="grid gap-3 sm:grid-cols-2">
        {PEOPLE.map((p) => (
          <li key={p.id} className="flex flex-col gap-2 rounded-md bg-card p-4">
            <h2 className="text-xl font-bold">{p.name}</h2>
            <p>{p.about}</p>
            <p className="flex-1 text-sm">{p.look}</p>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => start(p.id)}
              className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60"
            >
              {busy === p.id ? "Setting up..." : `Look around as ${p.name}`}
            </button>
          </li>
        ))}
      </ul>
      {captcha.widget}
      <p role="status" aria-live="polite" className="min-h-6 font-bold text-trouble">{error}</p>
      <p>
        Ready for your own? <Link href="/login?new=1" className="underline underline-offset-4">Create a free account</Link>
      </p>
    </div>
  );
}
