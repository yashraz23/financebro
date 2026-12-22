"use client";

import { useState, useTransition, type FormEvent } from "react";
import { addTransaction } from "@/app/(app)/actions";
import { runAction } from "@/lib/run-action";
import type { Account } from "@/lib/api";
import { formatMinor, parseAmountToMinor } from "@/lib/money";

type Kind = "purchase" | "refund" | "income";
const KIND_LABEL: Record<Kind, string> = { purchase: "Spent", refund: "Refund", income: "Money in" };

export function AddForm({ accounts }: { accounts: Account[] }) {
  const [accountId, setAccountId] = useState(accounts[0].id);
  const [kind, setKind] = useState<Kind>("purchase");
  const [amountText, setAmountText] = useState("");
  const [merchant, setMerchant] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const account = accounts.find((a) => a.id === accountId) ?? accounts[0];
  const amount = parseAmountToMinor(amountText, account.currency);
  const shown = amount ? formatMinor(amount, account.currency) : "";
  // SPEC §8: button labels say what happens.
  const action = !amount
    ? "Add"
    : kind === "purchase"
      ? `Add ${shown} to spending`
      : kind === "refund"
        ? `Add ${shown} refund`
        : `Add ${shown} money in`;

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!amount) {
      setMessage("Type an amount, like 23.40.");
      return;
    }
    start(async () => {
      const result = await runAction(() =>
        addTransaction({
          account_id: account.id,
          kind,
          amount_minor: amount,
          merchant: merchant.trim() || null,
          occurred_on: null,
        }),
      );
      if (result.ok) {
        setMessage(`Added ${shown}${merchant ? ` at ${merchant}` : ""}.`);
        setAmountText("");
        setMerchant("");
      } else {
        setMessage(result.error);
      }
    });
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" aria-describedby="add-status">
      <fieldset className="flex flex-wrap gap-2">
        <legend className="mb-1 font-bold">What happened?</legend>
        {(Object.keys(KIND_LABEL) as Kind[]).map((k) => (
          <label key={k} className={`cursor-pointer rounded-md border-2 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-sign-yellow px-3 py-2 ${kind === k ? "border-sign-yellow bg-card font-bold" : "border-current/30"}`}>
            <input type="radio" name="kind" value={k} checked={kind === k} onChange={() => setKind(k)} className="sr-only" />
            {KIND_LABEL[k]}
          </label>
        ))}
      </fieldset>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Amount ({account.currency})</span>
        <input value={amountText} onChange={(e) => setAmountText(e.target.value)} inputMode="decimal" required className="rounded-md border border-current/40 bg-card px-3 py-2 font-mono text-lg" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Where (optional)</span>
        <input value={merchant} onChange={(e) => setMerchant(e.target.value)} maxLength={120} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Account</span>
        <select value={accountId} onChange={(e) => setAccountId(e.target.value)} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base">
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} ({a.currency})
            </option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        {pending ? "Adding..." : action}
      </button>
      <p id="add-status" role="status" aria-live="polite" className="min-h-6">
        {message}
      </p>
    </form>
  );
}
