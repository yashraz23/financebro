"use client";

import { useState, useTransition, type FormEvent } from "react";
import type { ScamCheck as Result } from "@/lib/api";
import { runAction } from "@/lib/run-action";
import { checkMessage } from "./actions";

// SPEC §7.7 scam check: lists warning signs and never says a message is safe. Nothing is stored.
export function ScamCheck() {
  const [pending, start] = useTransition();
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const text = String(new FormData(e.currentTarget).get("message") ?? "").trim();
    if (!text) return setError("Paste the message first.");
    setResult(null);
    start(async () => {
      const r = await runAction(() => checkMessage(text));
      if (r.ok) {
        setResult(r.data);
        setError(null);
      } else {
        setResult(null);
        setError(r.error);
      }
    });
  };

  return (
    <section aria-labelledby="scam" className="flex flex-col gap-2 rounded-md bg-card p-4">
      <h2 id="scam" className="text-lg font-bold">Is this message a scam?</h2>
      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <label htmlFor="scam-message" className="text-sm">Paste a text, email or message you&apos;re unsure about. It isn&apos;t saved.</label>
        <textarea id="scam-message" name="message" rows={4} maxLength={5000} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
        <button type="submit" className="self-start rounded-md border-2 border-current px-3 py-2 text-sm font-bold disabled:opacity-60" disabled={pending}>Check for warning signs</button>
      </form>
      {error && <p role="alert" className="text-sm">{error}</p>}
      {result && (
        <div role="status" className="flex flex-col gap-1 text-sm" data-testid="scam-result">
          <p className="font-bold">{result.summary}</p>
          {result.warning_signs.length > 0 && <ul className="list-disc pl-5">{result.warning_signs.map((w) => <li key={w}>{w}</li>)}</ul>}
          <p>{result.advice}</p>
        </div>
      )}
    </section>
  );
}
