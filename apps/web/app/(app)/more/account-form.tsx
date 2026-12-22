"use client";

import { useState, useTransition, type FormEvent } from "react";
import { addAccount } from "@/app/(app)/actions";
import { runAction } from "@/lib/run-action";

type AccountType = "checking" | "savings" | "cash" | "credit_card";
const TYPES: Record<AccountType, string> = { checking: "Checking", savings: "Savings", cash: "Cash", credit_card: "Credit card" };

// A card for screenshot purchases, or a euro account for a trip (SPEC §6, §7.1).
export function AccountForm({ homeCurrency }: { homeCurrency: string | null }) {
  const [name, setName] = useState("");
  const [type, setType] = useState<AccountType>("credit_card");
  const [currency, setCurrency] = useState(homeCurrency ?? "USD");
  const [message, setMessage] = useState<string | null>(null);
  const [pending, start] = useTransition();

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    start(async () => {
      const result = await runAction(() => addAccount({ name: name.trim(), type, currency: currency.trim().toUpperCase() }));
      if (result.ok) {
        setMessage(`Added ${name.trim()}.`);
        setName("");
      } else {
        setMessage(result.error);
      }
    });
  };

  return (
    <details className="rounded-md bg-card px-4 py-3">
      <summary className="cursor-pointer font-bold">Add an account</summary>
      <form onSubmit={onSubmit} className="mt-3 flex flex-col gap-3">
        <label className="flex flex-col gap-1">
          <span className="font-bold">Name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} placeholder="Visa card" className="rounded-md border border-current/40 bg-background px-3 py-2 text-base" />
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Type</span>
          <select value={type} onChange={(e) => setType(e.target.value as AccountType)} className="rounded-md border border-current/40 bg-background px-3 py-2 text-base">
            {(Object.keys(TYPES) as AccountType[]).map((t) => (
              <option key={t} value={t}>
                {TYPES[t]}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Currency (3 letters, like USD or EUR)</span>
          <input value={currency} onChange={(e) => setCurrency(e.target.value)} required maxLength={3} pattern="[A-Za-z]{3}" className="w-28 rounded-md border border-current/40 bg-background px-3 py-2 font-mono text-base uppercase" />
        </label>
        <button type="submit" disabled={pending} className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
          {pending ? "Adding..." : name.trim() ? `Add ${name.trim()}` : "Add account"}
        </button>
        <p role="status" aria-live="polite" className="min-h-6">
          {message}
        </p>
      </form>
    </details>
  );
}
