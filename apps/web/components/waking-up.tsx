"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

// SPEC §11: the free API sleeps after 15 idle minutes and takes about a minute to wake. Show that,
// not an error, and reload as soon as it answers.
export function WakingUp({ apiUrl }: { apiUrl: string }) {
  const router = useRouter();
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    let stopped = false;
    const tick = setInterval(() => setSeconds((s) => s + 1), 1000);
    const poll = async () => {
      while (!stopped) {
        try {
          const res = await fetch(`${apiUrl}/health`, { cache: "no-store" });
          if (res.ok) {
            router.refresh();
            return;
          }
        } catch {
          /* still asleep */
        }
        await new Promise((r) => setTimeout(r, 4000));
      }
    };
    void poll();
    return () => {
      stopped = true;
      clearInterval(tick);
    };
  }, [apiUrl, router]);
  return (
    <section role="status" aria-live="polite" className="flex flex-col gap-2 rounded-md bg-card p-5">
      <h2 className="text-xl font-bold">Waking up, about a minute</h2>
      <p>The server naps when nobody&apos;s using it. Your Runway will appear by itself as soon as it&apos;s up.</p>
      <p className="font-mono text-sm">{seconds}s</p>
    </section>
  );
}
