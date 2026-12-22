"use client";

import Link from "next/link";
import { useState, useTransition, type FormEvent } from "react";
import { correctBalance, updateEstimate, whatIf } from "@/app/(app)/actions";
import { runAction } from "@/lib/run-action";
import type { Account, Line, Runway, Status } from "@/lib/api";
import { formatAbout, formatMinor, parseAmountToMinor } from "@/lib/money";
import { parseWhatIf } from "@/lib/what-if";
import { StatusBadge } from "@/components/status";
import { RunwayChart } from "./chart";
import { ArrivalsBoard, DeparturesBoard } from "./board";

// SPEC §8 signature moment 4: the sky behind the Runway shifts with the forecast.
const WEATHER: Record<Status, { className: string; label: string }> = {
  clear: { className: "weather-clear", label: "Clear skies" },
  tight: { className: "weather-hazy", label: "Hazy" },
  trouble: { className: "weather-stormy", label: "Stormy" },
};

function longDate(iso: string): string {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
}

function updatedAgo(updatedOn: string | null, today: string): string {
  // Both dates are the user's own calendar dates, from the API (never a UTC slice).
  if (!updatedOn) return "no balance yet";
  const days = Math.round((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${updatedOn}T00:00:00Z`)) / 86_400_000);
  return days <= 0 ? "updated today" : days === 1 ? "updated yesterday" : `updated ${days} days ago`;
}

function headline(line: Line, currency: string, buffer: number): string {
  // Name the first day the line dips, not the low point, which can be weeks later.
  const zero = formatMinor(0, currency, { whole: true });
  if (line.status === "trouble" && line.first_below.zero) {
    return `Heads up: at this pace you'd go below ${zero} around ${longDate(line.first_below.zero.date)}.`;
  }
  if (line.status === "tight") {
    if (line.first_below.buffer) {
      return `Tight from ${longDate(line.first_below.buffer.date)}: below your ${formatMinor(buffer, currency, { whole: true })} buffer, lowest about ${formatMinor(line.low.amount_minor, currency, { whole: true })} on ${longDate(line.low.date)}.`;
    }
    if (line.first_below.cautious_zero) {
      return `Tight: if spending runs high you'd go below ${zero} around ${longDate(line.first_below.cautious_zero.date)}.`;
    }
  }
  return "You're clear for the next 35 days.";
}

export function RunwayView({ runway, accounts }: { runway: Runway; accounts: Account[] }) {
  const currency = runway.currency ?? "USD";
  const [query, setQuery] = useState("");
  const [bent, setBent] = useState<Runway["what_if"] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const [correcting, setCorrecting] = useState(false);
  const shown = bent ?? runway;
  const weather = WEATHER[shown.status];
  const cashAccounts = accounts.filter((a) => (a.type === "checking" || a.type === "cash") && a.currency === currency);

  const onWhatIf = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const parsed = parseWhatIf(query, runway.today, currency, runway.days);
    if (!parsed.ok) {
      setMessage(parsed.error);
      return;
    }
    setMessage(null);
    start(async () => {
      const result = await runAction(() => whatIf(parsed.value.amountMinor, parsed.value.date));
      if (!result.ok || !result.data.what_if) {
        setMessage(result.ok ? "Couldn't bend the line." : result.error);
        return;
      }
      setBent(result.data.what_if);
      const after = result.data.what_if;
      setMessage(
        `${formatMinor(parsed.value.amountMinor, currency)} ${parsed.value.label} on ${longDate(parsed.value.date)}: ` +
          (after.status === runway.status ? `still ${after.status}` : `${runway.status} becomes ${after.status}`) +
          `, lowest about ${formatMinor(after.low.amount_minor, currency, { whole: true })} on ${longDate(after.low.date)}.`,
      );
    });
  };

  const onCorrect = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const amount = parseAmountToMinor(String(form.get("amount") ?? ""), currency, { allowNegative: true });
    const accountId = String(form.get("account") ?? "");
    if (amount === null || !accountId) {
      setMessage("Type the balance your bank shows, like 1140.25 (or -45.10 if overdrawn).");
      return;
    }
    start(async () => {
      const result = await runAction(() => correctBalance(accountId, amount));
      setMessage(result.ok ? "Balance updated." : result.error);
      if (result.ok) setCorrecting(false);
    });
  };

  return (
    <div className={`weather ${weather.className} flex flex-col gap-5 px-4 py-6 md:px-8`}>
      <header className="flex flex-col gap-1">
        <p className="text-sm tracking-widest uppercase">Money in your accounts</p>
        <p className="font-mono text-4xl font-bold md:text-5xl">{formatAbout(runway.balance_minor, currency).toUpperCase()}</p>
        <p className="text-sm">
          {updatedAgo(runway.balance_updated_on, runway.today)} ·{" "}
          <button type="button" className="underline underline-offset-4" onClick={() => setCorrecting((v) => !v)} aria-expanded={correcting}>
            Correct my balance
          </button>
        </p>
        {correcting && (
          <form onSubmit={onCorrect} className="mt-2 flex flex-wrap items-end gap-2 rounded-md bg-card p-3">
            <label className="flex flex-col text-sm">
              Account
              <select name="account" className="rounded border border-current/40 bg-card px-2 py-2 text-base">
                {cashAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col text-sm">
              Balance your bank shows
              <input name="amount" inputMode="text" placeholder="-45 if overdrawn" required className="w-40 rounded border border-current/40 bg-card px-2 py-2 text-base" />
            </label>
            <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-2 font-bold text-asphalt">
              Save balance
            </button>
          </form>
        )}
      </header>

      <section aria-labelledby="status-heading" className="flex flex-col gap-2">
        <h2 id="status-heading" className="sr-only">
          Status
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge status={shown.status} className="bg-card text-base" />
          <span className="text-sm">{weather.label}</span>
        </div>
        <p className="text-lg font-bold">{headline(shown, currency, runway.buffer_minor)}</p>
        {shown.status !== "clear" && shown.amount_to_keep_buffer_minor > 0 && runway.buffer_minor > 0 && (
          <p>
            Moving {formatMinor(shown.amount_to_keep_buffer_minor, currency, { whole: true })} into this account would keep your{" "}
            {formatMinor(runway.buffer_minor, currency, { whole: true })} buffer.
          </p>
        )}
        <p className="text-sm">
          Based on spending about {formatMinor(runway.daily_spend_minor, currency, { whole: true })} a day (cautious:{" "}
          {formatMinor(runway.cautious_daily_spend_minor, currency, { whole: true })}).
        </p>
      </section>

      {runway.rough && (
        <div role="note" className="rounded-md border-2 border-sign-yellow bg-card p-3 text-sm">
          Rough forecast: there isn&apos;t two weeks of history yet, so this uses{" "}
          {runway.daily_spend_minor > 0 ? `your estimate of ${formatMinor(runway.daily_spend_minor, currency, { whole: true })} a day` : "no daily spending at all"}
          .
          <EstimateForm currency={currency} />
        </div>
      )}

      <div className="rounded-md bg-card/80 p-3">
        <RunwayChart
          expected={runway.expected}
          cautious={runway.cautious}
          bent={bent ? { expected: bent.expected, cautious: bent.cautious } : undefined}
          buffer={runway.buffer_minor}
          currency={currency}
          today={runway.today}
          departures={shown.departures}
        />
      </div>

      <form onSubmit={onWhatIf} className="flex flex-col gap-2" aria-describedby="what-if-status">
        <label htmlFor="what-if" className="font-bold">
          Bend the line: try a purchase
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            id="what-if"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`$400 flight, ${longDate(runway.departures[0]?.date ?? runway.today).split(", ")[1] ?? "Jan 3"}`}
            className="w-full min-w-0 rounded-md border border-current/40 bg-card px-3 py-2 text-base sm:w-auto sm:flex-1"
          />
          <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-2 font-bold text-asphalt disabled:opacity-60">
            {pending ? "Bending..." : "Bend the line"}
          </button>
          {bent && (
            <button
              type="button"
              className="rounded-md border-2 border-current px-4 py-2 font-bold"
              onClick={() => {
                setBent(null);
                setMessage(null);
              }}
            >
              Back to my plan
            </button>
          )}
        </div>
        <p id="what-if-status" role="status" aria-live="polite" className="min-h-6 text-sm">
          {message}
        </p>
      </form>

      <div className="grid gap-4 lg:grid-cols-2">
        <DeparturesBoard departures={shown.departures} currency={currency} />
        <ArrivalsBoard arrivals={runway.arrivals} currency={currency} />
      </div>

      {(runway.unknown_amounts.length > 0 || runway.paid_from_other_accounts.length > 0 || runway.other_currency.length > 0) && (
        <section aria-labelledby="notes" className="flex flex-col gap-1 text-sm">
          <h2 id="notes" className="font-bold">
            Not on the line
          </h2>
          {runway.unknown_amounts.map((u) => (
            <p key={u.id}>
              No amount yet for {u.name}.{" "}
              {u.kind === "bill" ? (
                <Link href="/bills" className="underline underline-offset-4">Add it on Bills</Link>
              ) : (
                "Editing income arrives in a later update."
              )}
            </p>
          ))}
          {runway.paid_from_other_accounts.map((u) => (
            <p key={u.id}>{u.name} is paid from another account (like savings), so it doesn&apos;t touch this line.</p>
          ))}
          {runway.other_currency.map((u) => (
            <p key={u.id}>{u.name} is in another currency, so it isn&apos;t included.</p>
          ))}
        </section>
      )}
    </div>
  );
}

function EstimateForm({ currency }: { currency: string }) {
  const [text, setText] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const amount = parseAmountToMinor(text, currency);
    if (amount === null) {
      setNote("Type a daily amount, like 25.");
      return;
    }
    start(async () => {
      const result = await runAction(() => updateEstimate(amount));
      setNote(result.ok ? "Estimate saved." : result.error);
    });
  };
  return (
    <div className="mt-2 flex flex-wrap items-end gap-2">
      <span className="sr-only">Change your estimate:</span>
      <form onSubmit={onSubmit} className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col text-sm">
          Everyday spending per day ({currency})
          <input value={text} onChange={(e) => setText(e.target.value)} inputMode="decimal" className="w-28 rounded border border-current/40 bg-card px-2 py-1 text-base" />
        </label>
        <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-3 py-1.5 font-bold text-asphalt">
          Save my estimate
        </button>
      </form>
      <span role="status" className="text-sm">{note}</span>
    </div>
  );
}