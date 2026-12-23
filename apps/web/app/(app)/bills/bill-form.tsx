"use client";

import { useState, useTransition, type FormEvent } from "react";
import { addBill, markBillPaid, removeBill } from "@/app/(app)/actions";
import { runAction } from "@/lib/run-action";
import type { Bill } from "@/lib/api";
import { formatMinor, parseAmountToMinor } from "@/lib/money";

const REPEATS = [
  ["monthly", "Every month"],
  ["weekly", "Every week"],
  ["biweekly", "Every 2 weeks"],
  ["yearly", "Every year"],
  ["once", "Just once"],
] as const;

const TYPES = [
  "housing", "utilities", "insurance", "card_payment", "loan", "childcare",
  "medical", "education", "subscription", "tax", "other",
] as const;

function niceType(t: string): string {
  return t.replace("_", " ").replace(/^./, (c) => c.toUpperCase());
}

export function BillList({ bills }: { bills: Bill[] }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  if (bills.length === 0) return <p>No bills yet. Add rent, phone, subscriptions or anything else below.</p>;
  return (
    <section aria-labelledby="bill-list" className="flex flex-col gap-2">
      <h2 id="bill-list" className="sr-only">Your bills</h2>
      <ul className="flex flex-col gap-2" data-testid="bills">
        {bills.map((b) => (
          <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-card px-4 py-3">
            <span>
              <strong>{b.name}</strong>{" "}
              <span className="text-sm">
                · {niceType(b.type)} · next {b.next_due_on}
                {b.repeat_rule ? ` · ${b.repeat_rule.freq}` : " · once"}
              </span>
            </span>
            <span className="flex items-center gap-3">
              <span className="font-mono">{b.amount_minor === null ? "amount?" : formatMinor(b.amount_minor, b.currency)}</span>
              <button
                type="button"
                disabled={pending}
                className="rounded border-2 border-current px-2 py-1 text-sm font-bold"
                onClick={() =>
                  start(async () => {
                    const r = await runAction(() => markBillPaid(b.id, b.next_due_on));
                    setMessage(
                      r.ok
                        ? `Marked ${b.name} paid for ${b.next_due_on}` +
                            (r.data.transaction_id
                              ? " and recorded the payment."
                              : " (no payment recorded: no amount, or your balance already includes it).") +
                            ` Next due ${r.data.next_due_on}.`
                        : r.error,
                    );
                  })
                }
              >
                Mark {b.next_due_on} paid
              </button>
              <button
                type="button"
                disabled={pending}
                className="rounded px-2 py-1 text-sm underline underline-offset-4"
                onClick={() =>
                  start(async () => {
                    const r = await runAction(() => markBillPaid(b.id, b.next_due_on, false));
                    setMessage(
                      r.ok ? `Marked ${b.name} paid for ${b.next_due_on}, without adding a payment. Next due ${r.data.next_due_on}.` : r.error,
                    );
                  })
                }
              >
                Mark paid without adding a payment
              </button>
              <button
                type="button"
                disabled={pending}
                className="rounded px-2 py-1 text-sm underline underline-offset-4"
                onClick={() =>
                  start(async () => {
                    const r = await runAction(() => removeBill(b.id));
                    setMessage(r.ok ? `Removed ${b.name}.` : r.error);
                  })
                }
              >
                Remove {b.name}
              </button>
            </span>
          </li>
        ))}
      </ul>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </section>
  );
}

export function BillForm({ currency }: { currency: string }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const amountText = String(data.get("amount") ?? "").trim();
    const amount = amountText ? parseAmountToMinor(amountText, currency) : null;
    if (amountText && amount === null) {
      setMessage("That amount doesn't look right. Leave it empty if you don't know it yet.");
      return;
    }
    start(async () => {
      const r = await runAction(() => addBill({
        name: String(data.get("name")),
        amount_minor: amount,
        due_on: String(data.get("due_on")),
        repeat: String(data.get("repeat")) as (typeof REPEATS)[number][0],
        type: String(data.get("type")),
      }));
      setMessage(r.ok ? `Added ${data.get("name")}.` : r.error);
      if (r.ok) form.reset();
    });
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3 rounded-md bg-card p-4" aria-labelledby="add-bill">
      <h2 id="add-bill" className="text-lg font-bold">Add a bill</h2>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Name</span>
        <input name="name" required maxLength={80} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Amount ({currency}), if you know it</span>
        <input name="amount" inputMode="decimal" className="rounded-md border border-current/40 bg-card px-3 py-2 font-mono text-base" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Next due</span>
        <input name="due_on" type="date" required className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Repeats</span>
        <select name="repeat" defaultValue="monthly" className="rounded-md border border-current/40 bg-card px-3 py-2 text-base">
          {REPEATS.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Kind of bill</span>
        <select name="type" defaultValue="other" className="rounded-md border border-current/40 bg-card px-3 py-2 text-base">
          {TYPES.map((t) => (
            <option key={t} value={t}>{niceType(t)}</option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        {pending ? "Adding..." : "Add this bill"}
      </button>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </form>
  );
}
