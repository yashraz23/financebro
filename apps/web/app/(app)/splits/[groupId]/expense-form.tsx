"use client";

import { useEffect, useState, useTransition, type FormEvent } from "react";
import type { Account, Group, GroupExpense, SplitMethod } from "@/lib/api";
import { formatMinor, minorToInput, parseAmountToMinor } from "@/lib/money";
import { basisPointsToPercent, percentToBasisPoints } from "@/lib/percent";
import { runAction } from "@/lib/run-action";
import { addExpense, addRepeat, editExpense, previewSplit } from "../actions";
import { FREQ_LABEL, METHOD_LABEL } from "../words";

type Repeat = "never" | "weekly" | "biweekly" | "monthly";
const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";
// The accounts whose purchases count as everyday spending (money.ledger SPEND_ACCOUNT_TYPES).
const SPENDING_TYPES = new Set(["checking", "cash", "credit_card"]);

function todayLocal(): string {
  return new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD in the user's own time zone
}

/** Turns what was typed for one person into the number the API expects, or null if unclear. */
function readValue(method: SplitMethod, text: string, currency: string): number | null {
  if (method === "exact") return parseAmountToMinor(text, currency);
  if (method === "percent") return percentToBasisPoints(text);
  if (method === "shares") return /^\s*\d{1,6}\s*$/.test(text) && Number(text) >= 1 ? Number(text) : null;
  return null;
}

export function ExpenseForm({
  group,
  accounts,
  expense,
  onDone,
}: {
  group: Group;
  accounts: Account[];
  expense?: GroupExpense;
  onDone: (message: string) => void;
}) {
  const editing = expense !== undefined;
  const me = group.my_member_id;
  // People who left aren't offered for anything new. An expense being changed keeps showing them
  // where it already has them: as its payer (so the form never shows someone else in their place)
  // or in its split.
  const inSplit = (id: string) => expense?.shares.some((s) => s.member_id === id) ?? false;
  const active = group.members.filter((m) => m.status !== "left" || inSplit(m.id));
  const payers = group.members.filter((m) => m.status !== "left" || m.id === expense?.payer_member_id);
  const [description, setDescription] = useState(expense?.description ?? "");
  const [currency, setCurrency] = useState(expense?.currency ?? group.default_currency ?? "");
  const [amountText, setAmountText] = useState(expense ? minorToInput(Math.abs(expense.total_minor), expense.currency) : "");
  const [refund, setRefund] = useState(expense ? expense.total_minor < 0 : false);
  const [date, setDate] = useState(expense?.occurred_on ?? todayLocal());
  const [payer, setPayer] = useState(expense?.payer_member_id ?? me);
  const [method, setMethod] = useState<SplitMethod>(expense?.split_method ?? "equal");
  const [chosen, setChosen] = useState<Set<string>>(
    () => new Set(expense ? expense.shares.map((s) => s.member_id) : active.map((m) => m.id)),
  );
  const [values, setValues] = useState<Record<string, string>>(() => {
    if (!expense) return {};
    return Object.fromEntries(
      expense.shares.map((s) => [
        s.member_id,
        expense.split_method === "exact"
          ? minorToInput(Math.abs(s.amount_minor), expense.currency)
          : expense.split_method === "percent" && s.weight !== null
            ? basisPointsToPercent(s.weight)
            : String(s.weight ?? ""),
      ]),
    );
  });
  const [repeat, setRepeat] = useState<Repeat>("never");
  const spendAccounts = accounts.filter((a) => a.currency === currency && SPENDING_TYPES.has(a.type));
  const [recordOn, setRecordOn] = useState<string>("");
  const [previewState, setPreviewState] = useState<{ key: string; shares: number[] | null; error: string | null } | null>(null);
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);

  const code = currency.trim().toUpperCase();
  const validCode = /^[A-Z]{3}$/.test(code);
  const total = validCode ? parseAmountToMinor(amountText, code) : null;
  const people = active.filter((m) => chosen.has(m.id));
  const parsed = people.map((m) => (method === "equal" ? null : readValue(method, values[m.id] ?? "", code)));
  const valuesOk = method === "equal" || parsed.every((v) => v !== null);
  // Everything the preview depends on, as one string; null when there's nothing to ask about yet.
  const previewKey =
    total !== null && total > 0 && people.length > 0 && valuesOk
      ? JSON.stringify({ total_minor: total, refund, split_method: method, values: parsed })
      : null;

  // The shares come from the API (SPEC §2 rule 1); this only shows them. A result is shown only
  // while it still matches what's typed.
  useEffect(() => {
    if (previewKey === null) return;
    const timer = setTimeout(async () => {
      const r = await runAction(() => previewSplit(JSON.parse(previewKey)));
      setPreviewState(r.ok ? { key: previewKey, shares: r.data.shares, error: null } : { key: previewKey, shares: null, error: r.error });
    }, 250);
    return () => clearTimeout(timer);
  }, [previewKey]);
  const current = previewState !== null && previewState.key === previewKey ? previewState : null;
  const preview = current?.shares ?? null;
  const previewError = current?.error ?? null;

  const n = people.length;
  const splitWords = n === 1 ? `for ${people[0]?.status === "you" ? "you" : people[0]?.display_name}` : `split ${n} ways`;
  const amountWords = total !== null && total > 0 ? formatMinor(total, code) : null;
  const label = amountWords
    ? editing
      ? `Save ${amountWords}, ${splitWords}`
      : repeat !== "never"
        ? `Add ${amountWords} ${FREQ_LABEL[repeat]}, ${splitWords}`
        : `Add ${amountWords}, ${splitWords}`
    : editing
      ? "Save this expense"
      : "Add this expense";
  const canRecord = !editing && repeat === "never" && payer === me && !refund && spendAccounts.length > 0;

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!validCode) return setMessage("Pick a currency (a 3-letter code like USD).");
    if (total === null || total <= 0) return setMessage("That amount doesn't look right.");
    if (n === 0) return setMessage("Pick at least one person to split with.");
    if (!valuesOk) return setMessage(`Fill in ${METHOD_LABEL[method].toLowerCase()} for everyone in the split.`);
    if (previewError) return setMessage(previewError);
    const body = {
      description: description.trim(),
      total_minor: total,
      refund,
      currency: code,
      payer_member_id: payer,
      split_method: method,
      participants: people.map((m, i) => ({ member_id: m.id, value: parsed[i] ?? null })),
      occurred_on: date,
    };
    start(async () => {
      if (editing) {
        const r = await runAction(() => editExpense(expense.id, body));
        if (!r.ok) return setMessage(r.error);
        onDone(`Saved ${body.description}.` + (r.data.linked_purchase_updated ? " Your own purchase was updated to match." : ""));
      } else if (repeat !== "never") {
        const r = await runAction(() => addRepeat(group.id, { ...body, freq: repeat }));
        if (!r.ok) return setMessage(r.error);
        onDone(`Added ${body.description}, ${FREQ_LABEL[repeat]} from ${date}.`);
      } else {
        const record = canRecord && recordOn ? recordOn : undefined;
        const r = await runAction(() => addExpense(group.id, { ...body, record_on_account_id: record }));
        if (!r.ok) return setMessage(r.error);
        onDone(`Added ${body.description}.` + (record ? " It's in your spending too, at your share only." : ""));
      }
    });
  };

  const toggle = (id: string) =>
    setChosen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const shareFor = (id: string): string | null => {
    if (!preview) return null;
    const i = people.findIndex((m) => m.id === id);
    return i >= 0 && preview[i] !== undefined ? formatMinor(Math.abs(preview[i]), code) : null;
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3 rounded-md bg-card p-4" aria-labelledby="expense-form">
      <h2 id="expense-form" className="text-lg font-bold">{editing ? `Change ${expense.description}` : "Add an expense"}</h2>
      <label className="flex flex-col gap-1">
        <span className="font-bold">What was it</span>
        <input value={description} onChange={(e) => setDescription(e.target.value)} required maxLength={120} placeholder="Groceries" className={field} />
      </label>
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
            disabled={editing}
            maxLength={3}
            list="currencies"
            placeholder="USD"
            className={`${field} w-24 font-mono uppercase`}
          />
          <datalist id="currencies">
            {[...new Set([group.default_currency, ...group.balances.map((b) => b.currency), ...accounts.map((a) => a.currency)])]
              .filter(Boolean)
              .map((c) => (
                <option key={c} value={c ?? ""} />
              ))}
          </datalist>
        </label>
      </div>
      {editing && <p className="text-sm">The currency can&apos;t change. To use another one, delete this and add it again.</p>}
      <label className="flex items-center gap-2">
        <input type="checkbox" className="size-5" checked={refund} onChange={(e) => setRefund(e.target.checked)} />
        <span>This is money back (a refund)</span>
      </label>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className="font-bold">{repeat === "never" ? "Date" : "First date"}</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required className={field} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Paid by</span>
          <select value={payer} onChange={(e) => setPayer(e.target.value)} className={field}>
            {payers.map((m) => (
              <option key={m.id} value={m.id}>
                {m.status === "you" ? `You (${m.display_name})` : m.status === "left" ? `${m.display_name} (left)` : m.display_name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <fieldset className="flex flex-col gap-2">
        <legend className="font-bold">How to split</legend>
        <div className="grid grid-cols-2 gap-2">
          {(Object.keys(METHOD_LABEL) as SplitMethod[]).map((m) => (
            <label key={m} className={`flex items-center gap-2 rounded-md border-2 px-3 py-2 ${method === m ? "border-current font-bold" : "border-current/30"}`}>
              <input type="radio" name="method" value={m} checked={method === m} onChange={() => setMethod(m)} />
              {METHOD_LABEL[m]}
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="flex flex-col gap-2">
        <legend className="font-bold">Split between</legend>
        <ul className="flex flex-col gap-2">
          {active.map((m) => {
            const on = chosen.has(m.id);
            const share = on ? shareFor(m.id) : null;
            return (
              <li key={m.id} className="flex flex-wrap items-center justify-between gap-2">
                <label className="flex items-center gap-2">
                  <input type="checkbox" className="size-5" checked={on} onChange={() => toggle(m.id)} />
                  <span>
                    {m.status === "you" ? "You" : m.display_name}
                    {m.status === "guest" ? " (not joined yet)" : m.status === "left" ? " (left)" : ""}
                  </span>
                </label>
                <span className="flex items-center gap-2">
                  {on && method !== "equal" && (
                    <input
                      aria-label={`${METHOD_LABEL[method]} for ${m.status === "you" ? "you" : m.display_name}`}
                      value={values[m.id] ?? ""}
                      onChange={(e) => setValues((v) => ({ ...v, [m.id]: e.target.value }))}
                      inputMode={method === "shares" ? "numeric" : "decimal"}
                      placeholder={method === "percent" ? "%" : method === "shares" ? "1" : "0.00"}
                      className={`${field} w-24 font-mono`}
                    />
                  )}
                  {share && <span className="font-mono text-sm" data-testid="share-preview">{share}</span>}
                </span>
              </li>
            );
          })}
        </ul>
        {method === "percent" && <p className="text-sm">Percentages must add up to 100.</p>}
        {method === "exact" && <p className="text-sm">The amounts must add up to the total.</p>}
        {previewError && <p className="text-sm font-bold" role="alert">{previewError}</p>}
      </fieldset>
      {!editing && (
        <label className="flex flex-col gap-1">
          <span className="font-bold">Repeats</span>
          <select value={repeat} onChange={(e) => setRepeat(e.target.value as Repeat)} className={field}>
            <option value="never">Just once</option>
            <option value="weekly">Every week</option>
            <option value="biweekly">Every 2 weeks</option>
            <option value="monthly">Every month</option>
          </select>
          {repeat !== "never" && <span className="text-sm">It&apos;s added to the group on each date, starting {date}.</span>}
        </label>
      )}
      {canRecord && (
        <label className="flex flex-col gap-1">
          <span className="font-bold">Also add it to your spending</span>
          <select value={recordOn} onChange={(e) => setRecordOn(e.target.value)} className={field}>
            <option value="">No, it&apos;s already there (or paid another way)</option>
            {spendAccounts.map((a) => (
              <option key={a.id} value={a.id}>Yes, from {a.name} (only your share counts)</option>
            ))}
          </select>
        </label>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
          {pending ? "Saving..." : label}
        </button>
        <button type="button" onClick={() => onDone("")} className="rounded px-3 py-3 underline underline-offset-4">
          Cancel
        </button>
      </div>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </form>
  );
}
