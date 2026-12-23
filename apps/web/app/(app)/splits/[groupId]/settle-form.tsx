"use client";

import { useState, useTransition, type FormEvent } from "react";
import type { Group } from "@/lib/api";
import { formatMinor, minorToInput, parseAmountToMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";
import { recordSettlement } from "../actions";

const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";

/** The payment that would square the user up, from the API's own debts: what they owe most, else
 * what they're owed most. Nothing is calculated here. */
function suggestion(group: Group): { from: string; to: string; amount: number; currency: string } | null {
  const me = group.my_member_id;
  const debts = group.balances.flatMap((b) => b.debts.map((d) => ({ ...d, currency: b.currency })));
  const pick = (list: typeof debts) => list.reduce<(typeof debts)[number] | null>((best, d) => (!best || d.amount_minor > best.amount_minor ? d : best), null);
  const owe = pick(debts.filter((d) => d.from_member_id === me));
  const owed = pick(debts.filter((d) => d.to_member_id === me));
  const d = owe ?? owed;
  return d ? { from: d.from_member_id, to: d.to_member_id, amount: d.amount_minor, currency: d.currency } : null;
}

function todayLocal(): string {
  return new Date().toLocaleDateString("en-CA");
}

export function SettleForm({ group, onDone }: { group: Group; onDone: (message: string) => void }) {
  const me = group.my_member_id;
  const hint = suggestion(group);
  const others = group.members.filter((m) => m.id !== me);
  const [from, setFrom] = useState(hint?.from ?? me);
  const [to, setTo] = useState(hint?.to ?? others[0]?.id ?? "");
  const [currency, setCurrency] = useState(hint?.currency ?? group.default_currency ?? "");
  const [amountText, setAmountText] = useState(hint ? minorToInput(hint.amount, hint.currency) : "");
  const [note, setNote] = useState("");
  const [date, setDate] = useState(todayLocal());
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);

  const name = (id: string) => {
    const m = group.members.find((x) => x.id === id);
    return m?.status === "you" ? "you" : (m?.display_name ?? "someone");
  };
  const code = currency.trim().toUpperCase();
  const amount = /^[A-Z]{3}$/.test(code) ? parseAmountToMinor(amountText, code) : null;
  const shown = amount !== null && amount > 0 ? formatMinor(amount, code) : null;
  const label = shown
    ? from === me
      ? `Record ${shown} paid to ${name(to)}`
      : to === me
        ? `Record ${shown} from ${name(from)}`
        : `Record ${name(from)} paying ${name(to)} ${shown}`
    : "Record this payment";
  const currencies = [...new Set([...group.balances.map((b) => b.currency), group.default_currency].filter(Boolean))] as string[];

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (amount === null || amount <= 0) return setMessage("That amount doesn't look right.");
    if (from === to) return setMessage("Pick two different people.");
    start(async () => {
      const r = await runAction(() =>
        recordSettlement(group.id, {
          from_member_id: from,
          to_member_id: to,
          amount_minor: amount,
          currency: code,
          occurred_on: date,
          method_note: note.trim() || null,
        }),
      );
      if (!r.ok) return setMessage(r.error);
      onDone(`Recorded ${shown}. ${from === me || to === me ? "The other person can see it, and dispute it if it's wrong." : ""}`);
    });
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3 rounded-md bg-card p-4" aria-labelledby="settle-form">
      <h2 id="settle-form" className="text-lg font-bold">Settle up</h2>
      <p className="text-sm">Record a payment made another way (cash, a bank transfer, an app). Nothing is sent from here.</p>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className="font-bold">Who paid</span>
          <select value={from} onChange={(e) => setFrom(e.target.value)} className={field}>
            {group.members.map((m) => (
              <option key={m.id} value={m.id}>{m.status === "you" ? "You" : m.display_name}</option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Who got it</span>
          <select value={to} onChange={(e) => setTo(e.target.value)} className={field}>
            {group.members.map((m) => (
              <option key={m.id} value={m.id}>{m.status === "you" ? "You" : m.display_name}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="grid grid-cols-[1fr_auto] gap-2">
        <label className="flex flex-col gap-1">
          <span className="font-bold">Amount</span>
          <input value={amountText} onChange={(e) => setAmountText(e.target.value)} required inputMode="decimal" className={`${field} font-mono`} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Currency</span>
          <input
            value={currency}
            onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            required
            maxLength={3}
            list="settle-currencies"
            className={`${field} w-24 font-mono uppercase`}
          />
          <datalist id="settle-currencies">
            {currencies.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
        </label>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className="font-bold">Date</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required className={field} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Note (optional)</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={120} placeholder="Bank transfer" className={field} />
        </label>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
          {pending ? "Recording..." : label}
        </button>
        <button type="button" onClick={() => onDone("")} className="rounded px-3 py-3 underline underline-offset-4">
          Cancel
        </button>
      </div>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </form>
  );
}
