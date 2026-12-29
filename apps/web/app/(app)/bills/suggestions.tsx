"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, useTransition, type FormEvent } from "react";
import type { BillSuggestion, CalendarImport, CalendarStatus } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";
import { addSuggestedBill, connectGoogle, disconnectGoogle, notABill } from "./suggestion-actions";

const button = "rounded-md border-2 border-current px-3 py-2 text-sm font-bold disabled:opacity-60";
const REPEAT: Record<BillSuggestion["repeat"], string> = {
  once: "once",
  weekly: "every week",
  biweekly: "every 2 weeks",
  monthly: "every month",
  yearly: "every year",
};

function imported(r: CalendarImport): string {
  if (r.suggested === 0) return r.checked === 0 ? "Nothing new in that calendar." : "No new bills found in that calendar.";
  return `Found ${r.suggested} possible bill${r.suggested === 1 ? "" : "s"}. Check them below.`;
}

export function SuggestedBills({ suggestions, home }: { suggestions: BillSuggestion[]; home: string | null }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  if (suggestions.length === 0 && !message) return null;
  return (
    <section aria-labelledby="suggested" className="flex flex-col gap-2">
      <h2 id="suggested" className="text-lg font-bold">Suggested bills</h2>
      <p className="text-sm">Nothing is added until you say so.</p>
      <ul className="flex flex-col gap-2" data-testid="suggested-bills">
        {suggestions.map((s) => {
          const amount = s.amount_minor !== null && (s.currency ?? home) ? formatMinor(s.amount_minor, (s.currency ?? home)!) : null;
          const what = s.source === "repeat"
            ? `You've paid ${s.name}${amount ? ` ${amount}` : ""} ${REPEAT[s.repeat]} (${s.times_seen ?? 3} times so far).`
            : `${s.source === "coach" ? "The Coach suggested" : "From your calendar"}: ${s.name}${amount ? `, ${amount}` : ", amount not given"}, ${REPEAT[s.repeat]}, next on ${s.due_on}.`;
          return (
            <li key={s.id} className="flex flex-col gap-2 rounded-md bg-card px-4 py-3">
              <p className="text-sm">{what}</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className="rounded-md bg-sign-yellow px-3 py-2 text-sm font-bold text-asphalt disabled:opacity-60" disabled={pending}
                  onClick={() => start(async () => {
                    const r = await runAction(() => addSuggestedBill(s.id));
                    setMessage(r.ok ? `Added ${s.name} to your bills.` : r.error);
                  })}>
                  Add {s.name} as a bill
                </button>
                <button type="button" className={button} disabled={pending}
                  onClick={() => start(async () => {
                    const r = await runAction(() => notABill(s.id));
                    setMessage(r.ok ? `Got it: ${s.name} isn't a bill. It won't be suggested again.` : r.error);
                  })}>
                  Not a bill
                </button>
              </div>
            </li>
          );
        })}
      </ul>
      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="suggestions-message">{message}</p>
    </section>
  );
}

export function CalendarImportSection({ status }: { status: CalendarStatus }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const router = useRouter();

  const onFile = () =>
    start(async () => {
      const picked = file.current?.files?.[0];
      if (!picked) return;
      if (picked.size > 1_000_000) return setMessage("That calendar file is over 1 MB. Export a shorter range.");
      try {
        const res = await fetch("/bills/calendar", { method: "POST", headers: { "Content-Type": "text/calendar" }, body: await picked.arrayBuffer() });
        const body = await res.json().catch(() => ({ detail: "Something went wrong. Try again." }));
        setMessage(res.ok ? imported(body as CalendarImport) : (body.detail ?? "Something went wrong. Try again."));
        if (res.ok) router.refresh(); // a Route Handler, not a Server Action: show the new suggestions
      } catch {
        setMessage("Couldn't send the file. Check your connection and try again.");
      } finally {
        if (file.current) file.current.value = "";
      }
    });

  const onGoogle = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const url = String(new FormData(form).get("url") ?? "").trim();
    if (!url) return setMessage("Paste the secret address first.");
    start(async () => {
      const r = await runAction(() => connectGoogle(url));
      setMessage(r.ok ? `Connected. ${imported(r.data)} It's checked again every morning.` : r.error);
      if (r.ok) form.reset();
    });
  };

  return (
    <section aria-labelledby="calendar" className="flex flex-col gap-3 rounded-md bg-card p-4">
      <h2 id="calendar" className="text-lg font-bold">Find bills in your calendar</h2>
      <p className="text-sm">
        Only events that look like bills become suggestions, and only the ones you add are kept. Invitations from other people are ignored.
      </p>
      <label className="flex flex-col gap-1">
        <span className="text-sm font-bold">Upload a calendar file (.ics, up to 1 MB)</span>
        <input ref={file} type="file" accept=".ics,text/calendar" disabled={pending} onChange={onFile} className="text-sm" data-testid="ics-input" />
      </label>
      {status.google ? (
        <div className="flex flex-col gap-1 text-sm">
          <p>
            Google Calendar is connected.{" "}
            {status.google.last_checked_at ? `Last checked ${status.google.last_checked_at.slice(0, 10)}.` : "Not checked yet."}
          </p>
          {status.google.problem && <p role="alert">{status.google.problem}</p>}
          <button type="button" className={`${button} self-start`} disabled={pending}
            onClick={() => start(async () => {
              const r = await runAction(() => disconnectGoogle());
              setMessage(r.ok ? "Google Calendar is disconnected. To be safe, reset the secret address in Google Calendar's settings too." : r.error);
            })}>
            Disconnect Google Calendar
          </button>
        </div>
      ) : (
        <form onSubmit={onGoogle} className="flex flex-col gap-2">
          <label className="flex flex-col gap-1">
            <span className="text-sm font-bold">Or keep a Google Calendar connected</span>
            <span className="text-xs">
              In Google Calendar on a computer: Settings, your calendar, &quot;Secret address in iCal format&quot;. It works like a password: it&apos;s stored encrypted and never shown again.
            </span>
            <input name="url" type="password" autoComplete="off" spellCheck={false} placeholder="https://calendar.google.com/calendar/ical/.../basic.ics"
              className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
          </label>
          <button type="submit" className={`${button} self-start`} disabled={pending}>Connect Google Calendar</button>
        </form>
      )}
      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="calendar-message">{message}</p>
    </section>
  );
}
