"use client";

import { useId, useState, useTransition, type FormEvent } from "react";
import { confirmProposal, discardProposal, type ConfirmInput } from "@/app/(app)/actions";
import type { Account, InboxProposal, ProposalKind } from "@/lib/api";
import { formatMinor, minorToInput, parseAmountToMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";

const KIND_LABEL: Record<ProposalKind, string> = {
  purchase: "Spent",
  refund: "Refund",
  transfer_out: "Money sent",
  transfer_in: "Money received",
};

const UNSURE_LABEL: Record<string, string> = {
  amount: "the amount",
  currency: "the currency",
  merchant: "who it was",
  date: "the date",
  kind: "whether money went out or came in",
  category: "the category",
};

// SPEC §8: the button says what happens.
function actionLabel(kind: ProposalKind, pendingHold: boolean, shown: string, bill: string | null): string {
  if (!shown) return "Add";
  if (bill) return `Add ${shown} and mark ${bill} paid`;
  if (kind === "purchase") return pendingHold ? `Add pending ${shown} hold` : `Add ${shown} to spending`;
  if (kind === "refund") return `Add ${shown} refund`;
  if (kind === "transfer_out") return `Add ${shown} sent`;
  return `Add ${shown} received`;
}

function suggestedAccount(p: InboxProposal, accounts: Account[]): string {
  const hold = p.replaces_hold?.account_id;
  if (hold && accounts.some((a) => a.id === hold)) return hold; // the box starts ticked
  if (p.account_id && accounts.some((a) => a.id === p.account_id)) return p.account_id;
  return (accounts.find((a) => a.currency === p.currency) ?? accounts[0])?.id ?? "";
}

export function ProposalCard({
  proposal: p,
  accounts,
  onDone,
}: {
  proposal: InboxProposal;
  accounts: Account[];
  onDone: (message: string) => void; // shown by the Inbox, so it outlives this card
}) {
  const id = useId();
  const [accountId, setAccountId] = useState(() => suggestedAccount(p, accounts));
  const account = accounts.find((a) => a.id === accountId);
  const sameCurrency = !p.currency || account?.currency === p.currency;
  const [kind, setKind] = useState<ProposalKind>(p.kind);
  // The amount read from the screen only fills the box while the account is in that currency.
  // Switching to an account in another currency empties it: the user types what that account
  // paid, never the same number in a different currency.
  const prefill = (currency: string | undefined) =>
    p.amount_minor !== null && p.currency && currency === p.currency ? minorToInput(p.amount_minor, p.currency) : "";
  const [amountText, setAmountText] = useState(() => prefill(account?.currency ?? p.currency ?? undefined));
  const chooseAccount = (id: string) => {
    const next = accounts.find((a) => a.id === id);
    if (next && next.currency !== account?.currency) setAmountText(prefill(next.currency));
    setAccountId(id);
  };
  const [merchant, setMerchant] = useState(p.merchant ?? "");
  const [date, setDate] = useState(p.occurred_on ?? p.suggested_date);
  const [replaceHold, setReplaceHold] = useState(Boolean(p.replaces_hold));
  const [paysBill, setPaysBill] = useState(Boolean(p.pays_bill?.preselect) && !p.replaces_hold);
  const holdAccount = p.replaces_hold?.account_id ?? null;
  const [message, setMessage] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, start] = useTransition();

  if (accounts.length === 0) {
    return (
      <div className="rounded-md bg-background p-3">
        <p>Add an account first (on More), then come back to add this.</p>
      </div>
    );
  }

  const currency = account?.currency ?? p.currency ?? "USD";
  const amount = amountText.trim() ? parseAmountToMinor(amountText, currency) : null;
  const shown = amount ? formatMinor(amount, currency) : "";
  const pendingHold = p.pending && kind === "purchase";
  const unsure = p.unsure_about.filter((f) => f in UNSURE_LABEL);
  const check = (field: string) => unsure.includes(field);

  const onConfirm = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!amount) {
      setMessage(sameCurrency ? "Type the amount first, like 23.40." : `Type what it cost in ${currency}.`);
      return;
    }
    const input: ConfirmInput = { account_id: accountId, kind, amount_minor: amount, occurred_on: date };
    if (merchant.trim() !== (p.merchant ?? "")) input.merchant = merchant.trim();
    if (replaceHold && p.replaces_hold && kind === "purchase") input.replace_hold_id = p.replaces_hold.id;
    else if (paysBill && p.pays_bill && (kind === "purchase" || kind === "transfer_out")) {
      input.pays_bill_id = p.pays_bill.id;
      input.pays_bill_due_on = p.pays_bill.due_on; // the date shown, not whatever is due by now
    }
    start(async () => {
      const result = await runAction(() => confirmProposal(p.id, input));
      if (result.ok) {
        setDone(true);
        setMessage(`Added ${shown}${merchant ? ` at ${merchant}` : ""}.`);
        onDone(`Added ${shown}${merchant ? ` at ${merchant}` : ""}.`);
      } else {
        setMessage(result.error);
      }
    });
  };

  const onDiscard = () =>
    start(async () => {
      const result = await runAction(() => discardProposal(p.id));
      if (result.ok) {
        setDone(true);
        setMessage("Discarded.");
        onDone(`Discarded ${KIND_LABEL[kind].toLowerCase()}${merchant ? ` at ${merchant}` : ""}.`);
      } else {
        setMessage(result.error);
      }
    });

  if (done) {
    return (
      <p role="status" className="rounded-md bg-background px-3 py-2">
        {message}
      </p>
    );
  }

  const field = "rounded-md border border-current/40 bg-background px-3 py-2 text-base";
  const flagged = "border-2 border-sign-yellow";
  return (
    <form onSubmit={onConfirm} className="flex flex-col gap-3 rounded-md bg-background p-3" aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} className="font-bold">
        {KIND_LABEL[kind]}
        {merchant ? ` at ${merchant}` : ""}
        {pendingHold ? " (pending)" : ""}
      </h3>

      {unsure.length > 0 ? (
        <p className="text-sm">
          <strong>Check this:</strong> we weren&apos;t sure about {unsure.map((f) => UNSURE_LABEL[f]).join(", ")}.
        </p>
      ) : null}
      {p.duplicates.length > 0 ? (
        <div role="note" className="rounded-md border-2 border-trouble px-3 py-2 text-sm">
          <strong>Possible duplicate:</strong>{" "}
          {p.duplicates
            .map(
              (d) =>
                `${formatMinor(d.amount_minor, d.currency)}${d.merchant ? ` at ${d.merchant}` : ""} on ${d.date} (${d.source === "transaction" ? "already added" : "another screenshot"})`,
            )
            .join("; ")}
          . Add it only if it&apos;s a separate payment.
        </div>
      ) : null}
      {pendingHold ? (
        <p className="text-sm">A pending hold counts now and is settled when the final charge shows up.</p>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className="font-bold">
            Amount ({currency}){check("amount") ? " - check" : ""}
          </span>
          <input
            value={amountText}
            onChange={(e) => setAmountText(e.target.value)}
            inputMode="decimal"
            className={`${field} font-mono text-lg ${check("amount") || !amountText ? flagged : ""}`}
          />
          {!sameCurrency && p.amount_text ? (
            <span className="text-sm">
              The screenshot shows {p.amount_text} ({p.currency}). Type what it cost in {currency}, or pick a {p.currency} account.
            </span>
          ) : null}
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">What happened{check("kind") ? " - check" : ""}</span>
          <select value={kind} onChange={(e) => setKind(e.target.value as ProposalKind)} className={`${field} ${check("kind") ? flagged : ""}`}>
            {(Object.keys(KIND_LABEL) as ProposalKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Where{check("merchant") ? " - check" : ""}</span>
          <input value={merchant} onChange={(e) => setMerchant(e.target.value)} maxLength={120} className={`${field} ${check("merchant") ? flagged : ""}`} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-bold">Date{check("date") ? " - not shown, check" : ""}</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required className={`${field} ${check("date") ? flagged : ""}`} />
        </label>
        <label className="flex flex-col gap-1 sm:col-span-2">
          <span className="font-bold">Account</span>
          <select
            value={accountId}
            onChange={(e) => chooseAccount(e.target.value)}
            required
            disabled={replaceHold && holdAccount !== null && kind === "purchase"}
            className={field}
          >
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} ({a.currency})
              </option>
            ))}
          </select>
        </label>
      </div>

      {p.replaces_hold && kind === "purchase" ? (
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={replaceHold}
            onChange={(e) => {
              setReplaceHold(e.target.checked);
              // A hold is settled on the account it's on.
              if (e.target.checked && holdAccount) chooseAccount(holdAccount);
              if (e.target.checked) setPaysBill(false);
            }}
            className="mt-1 size-5"
          />
          <span>
            This replaces your pending {formatMinor(p.replaces_hold.amount_minor, p.replaces_hold.currency)} hold
            {p.replaces_hold.merchant ? ` at ${p.replaces_hold.merchant}` : ""} from {p.replaces_hold.date}
            {!replaceHold ? ". If it's the same purchase, tick this, or it will be counted twice." : ""}
          </span>
        </label>
      ) : null}
      {p.pays_bill && (kind === "purchase" || kind === "transfer_out") ? (
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={paysBill}
            onChange={(e) => {
              setPaysBill(e.target.checked);
              if (e.target.checked) setReplaceHold(false);
            }}
            className="mt-1 size-5"
          />
          <span>
            This pays your {p.pays_bill.name} bill due {p.pays_bill.due_on}
            {p.pays_bill.amount_minor !== null ? ` (${formatMinor(p.pays_bill.amount_minor, p.pays_bill.currency)})` : ""}. It
            will be marked paid and won&apos;t be counted twice.
          </span>
        </label>
      ) : null}

      <div className="flex flex-wrap gap-3">
        <button type="submit" disabled={busy} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
          {busy
            ? "Saving..."
            : actionLabel(kind, pendingHold, shown, paysBill && p.pays_bill && (kind === "purchase" || kind === "transfer_out") ? p.pays_bill.name : null)}
        </button>
        <button type="button" onClick={onDiscard} disabled={busy} className="rounded-md border-2 border-current/40 px-4 py-3 font-bold disabled:opacity-60">
          Discard
        </button>
      </div>
      <p role="status" aria-live="polite" className="min-h-6">
        {message}
      </p>
    </form>
  );
}
