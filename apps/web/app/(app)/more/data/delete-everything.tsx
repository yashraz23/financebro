"use client";

import { useRef, useState, type FormEvent } from "react";
import { clearInvite } from "@/lib/invite-stash";
import { runAction } from "@/lib/run-action";
import { deleteEverything } from "./actions";

const WORDS = "delete everything";

export function DeleteEverything() {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const signOut = useRef<HTMLFormElement>(null);
  const ready = typed.trim().toLowerCase() === WORDS;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    const result = await runAction(() => deleteEverything(WORDS));
    if (!result.ok) {
      setError(result.error);
      setBusy(false);
      return;
    }
    clearInvite();
    signOut.current?.submit(); // clears the login cookie and this device's notifications (sw.js)
  }

  return (
    <section aria-labelledby="delete" className="flex flex-col gap-3 rounded-md border-2 border-trouble bg-card p-4">
      <h2 id="delete" className="text-lg font-bold">Delete everything</h2>
      <p>This deletes your account and everything stored about you, right away. It can&apos;t be undone.</p>
      <ul className="list-disc pl-5 text-sm">
        <li>
          Shared expenses belong to the group too. Other members keep them, with the name you used there. Rename yourself in
          the group first if you don&apos;t want that.
        </li>
        <li>Groups with nobody else signed in are deleted.</li>
        <li>Database backups keep a copy until they expire (see the privacy page).</li>
      </ul>
      <form onSubmit={onSubmit} className="flex flex-col gap-3">
        <label className="flex flex-col gap-1">
          <span>
            Type <strong>{WORDS}</strong> to confirm
          </span>
          <input
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            autoCapitalize="none"
            className="rounded-md border border-current/40 bg-background px-3 py-2 text-base"
          />
        </label>
        <button type="submit" disabled={!ready || busy} className="self-start rounded-md border-2 border-trouble px-4 py-2 font-bold disabled:opacity-60">
          {busy ? "Deleting..." : "Delete my account and data"}
        </button>
        <p role="status" aria-live="polite" className="min-h-6 font-bold text-trouble">{error}</p>
      </form>
      <form ref={signOut} action="/auth/signout" method="post" hidden />
    </section>
  );
}
