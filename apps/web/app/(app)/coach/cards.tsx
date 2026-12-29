"use client";

// The fixed list of Coach cards (SPEC §8). Each loads its own numbers from the API, so a model
// can never put a made-up figure on screen.
import Link from "next/link";
import { useEffect, useState } from "react";
import type { Bill, BillSuggestion, CoachCard, GroupList, Runway, Spending } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { myBalanceWords } from "../splits/words";
import type { ActionResult } from "@/lib/with-session";
import { loadBills, loadGroups, loadRunway, loadSpending, loadSuggestions, loadWhatIf } from "./actions";

const box = "flex flex-col gap-1 rounded-md border-2 border-current/20 bg-card px-4 py-3 text-sm";

function useLoad<T>(load: () => Promise<ActionResult<T>>): { data: T | null; error: string | null } {
  const [state, setState] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  useEffect(() => {
    let live = true;
    load().then((r) => live && setState(r.ok ? { data: r.data, error: null } : { data: null, error: r.error }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return state;
}

function Shell({ title, error, children }: { title: string; error: string | null; children: React.ReactNode }) {
  return (
    <div className={box} data-testid="coach-card">
      <p className="font-bold">{title}</p>
      {error ? <p role="alert">{error}</p> : children ?? <p role="status">Loading...</p>}
    </div>
  );
}

const STATUS: Record<string, string> = { clear: "Clear", tight: "Tight", trouble: "Trouble" };

function Forecast({ whatIf }: { whatIf?: { amount_minor: number; date: string } }) {
  const { data, error } = useLoad<Runway>(() => (whatIf ? loadWhatIf(whatIf.amount_minor, whatIf.date) : loadRunway()));
  const cur = data?.currency;
  const line = whatIf && data?.what_if ? data.what_if : data; // after the purchase, for a what-if
  return (
    <Shell title={whatIf && cur ? `Runway with ${formatMinor(whatIf.amount_minor, cur)} on ${whatIf.date}` : "Your Runway"} error={error}>
      {data && cur ? (
        <>
          <p>Status{whatIf ? " after it" : ""}: <strong>{STATUS[line!.status] ?? line!.status}</strong></p>
          <p>Lowest point: {formatMinor(line!.low.amount_minor, cur)} on {line!.low.date}</p>
          <p>Balance now: {formatMinor(data.balance_minor, cur)}</p>
          <Link href="/" className="underline underline-offset-4">Open the Runway</Link>
        </>
      ) : data ? <p>Add a balance to see your Runway.</p> : null}
    </Shell>
  );
}

function SpendingCard({ days }: { days: number }) {
  const { data, error } = useLoad<Spending>(() => loadSpending(days));
  return (
    <Shell title={`Spending, last ${days} days`} error={error}>
      {data ? (
        data.totals.length === 0 ? <p>No spending recorded.</p> : (
          <>
            {data.totals.map((t) => <p key={t.currency}>Total: <strong>{formatMinor(t.spent_minor, t.currency)}</strong></p>)}
            <ul>{data.by_category.slice(0, 5).map((c) => <li key={c.category + c.currency}>{c.category}: {formatMinor(c.spent_minor, c.currency)}</li>)}</ul>
          </>
        )
      ) : null}
    </Shell>
  );
}

function Bills({ ids }: { ids: string[] }) {
  const { data, error } = useLoad<Bill[]>(loadBills);
  const shown = data?.filter((b) => ids.includes(b.id)) ?? null;
  return (
    <Shell title="Bills" error={error}>
      {shown ? (
        <ul>{shown.map((b) => <li key={b.id}>{b.name}: {b.amount_minor === null ? "amount not set" : formatMinor(b.amount_minor, b.currency)}, next on {b.next_due_on}</li>)}</ul>
      ) : null}
    </Shell>
  );
}

function Splits({ ids }: { ids: string[] }) {
  const { data, error } = useLoad<GroupList>(loadGroups);
  const shown = data?.groups.filter((g) => ids.includes(g.id)) ?? null;
  return (
    <Shell title="Shared groups" error={error}>
      {shown ? (
        <ul>
          {shown.map((g) => (
            <li key={g.id}>
              <Link href={`/splits/${g.id}`} className="underline underline-offset-4">{g.name}</Link>:{" "}
              {g.my_balances.length === 0 ? "settled up" : g.my_balances.map((b) => myBalanceWords(b.net_minor, b.currency, b.open)).join(", ")}
            </li>
          ))}
        </ul>
      ) : null}
    </Shell>
  );
}

function Proposal({ ids }: { ids: string[] }) {
  const { data, error } = useLoad<BillSuggestion[]>(loadSuggestions);
  const shown = data?.filter((s) => ids.includes(s.id)) ?? null;
  return (
    <Shell title="Suggested bill" error={error}>
      {shown ? (
        shown.length === 0 ? <p>Already handled.</p> : (
          <>
            {shown.map((s) => <p key={s.id}>{s.name}{s.amount_minor !== null && s.currency ? `, ${formatMinor(s.amount_minor, s.currency)}` : ""}, from {s.due_on}</p>)}
            <Link href="/bills" className="underline underline-offset-4">Review it on the Bills page</Link>
          </>
        )
      ) : null}
    </Shell>
  );
}

function Sources({ sources }: { sources: { url: string; title: string; tax_year: number | null }[] }) {
  return (
    <div className={box} data-testid="coach-card">
      <p className="font-bold">IRS sources</p>
      <ul>
        {sources.filter((s) => s.url.startsWith("https://www.irs.gov/")).map((s) => (
          <li key={s.url}>
            <a href={s.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">{s.title}</a>
            {s.tax_year ? `, tax year ${s.tax_year}` : ""}
          </li>
        ))}
      </ul>
      <p className="text-xs">General information, not tax advice. Check with a tax professional for your situation.</p>
    </div>
  );
}

export function CardView({ card }: { card: CoachCard }) {
  switch (card.type) {
    case "ForecastCard":
      return <Forecast whatIf={card.what_if} />;
    case "SpendingCard":
      return <SpendingCard days={card.days} />;
    case "BillCard":
      return <Bills ids={card.ids} />;
    case "SplitCard":
      return <Splits ids={card.ids} />;
    case "ProposalCard":
      return <Proposal ids={card.ids} />;
    case "SourceCard":
      return <Sources sources={card.sources} />;
    default:
      return null;
  }
}
