"use client";

import { useId, useState, useTransition, type FormEvent } from "react";
import { confirmProposal, discardProposal, type ConfirmInput } from "@/app/(app)/actions";
import { createGroupWithGuests } from "@/app/(app)/splits/actions";
import type { Account, InboxProposal, ProposalKind, SplitMethod, SplitTarget } from "@/lib/api";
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
  groups,
  onDone,
}: {
  proposal: InboxProposal;
  accounts: Account[];
  groups: SplitTarget[];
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
  // Split (SPEC §7.1 step 6) and Split Buddy's suggestion (step 5): only ever pre-filled, never sent
  // without the user's tap.
  const suggestion = p.split_suggestion && groups.some((g) => g.id === p.split_suggestion?.group_id) ? p.split_suggestion : null;
  const [splitOn, setSplitOn] = useState(false);
  const [splitGroupId, setSplitGroupId] = useState(suggestion?.group_id ?? "");
  const splitGroup = groups.find((g) => g.id === splitGroupId) ?? null;
  const splitMembers = splitGroup?.members.filter((m) => m.status !== "left") ?? [];
  const [splitPeople, setSplitPeople] = useState<Set<string> | null>(
    suggestion ? new Set(suggestion.participants.map((x) => x.member_id)) : null,
  );
  const chosenPeople = splitMembers.filter((m) => (splitPeople ? splitPeople.has(m.id) : true));
  const [useLastTime, setUseLastTime] = useState(Boolean(suggestion && suggestion.split_method !== "equal"));
  const [newGroupName, setNewGroupName] = useState("Shared costs");
  const [newGroupMe, setNewGroupMe] = useState("");
  const [newGroupNames, setNewGroupNames] = useState("");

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

  const canSplit = kind === "purchase" && !pendingHold && !(replaceHold && p.replaces_hold) && !(paysBill && p.pays_bill);
  const splitting = splitOn && canSplit;
  const guestNames = newGroupNames.split(",").map((n) => n.trim()).filter(Boolean);
  // "Same way as last time" only fits the same people: weights stop adding up once someone is
  // left out, so then it's split equally (and the card says so).
  const lastTimePeople = new Set(suggestion?.participants.map((x) => x.member_id) ?? []);
  const sameAsLastTime =
    suggestion !== null &&
    splitGroupId === suggestion.group_id &&
    suggestion.split_method !== "equal" &&
    chosenPeople.length === lastTimePeople.size &&
    chosenPeople.every((m) => lastTimePeople.has(m.id));
  const splitCount = groups.length === 0 ? guestNames.length + 1 : chosenPeople.length;

  const splitBody = (): ConfirmInput["split"] | string => {
    if (!splitGroup) return "Pick a group to split with.";
    if (chosenPeople.length === 0) return "Pick at least one person to split with.";
    if (useLastTime && sameAsLastTime && suggestion) {
      const weights = new Map(suggestion.participants.map((x) => [x.member_id, x.value]));
      return {
        group_id: splitGroup.id,
        split_method: suggestion.split_method as SplitMethod,
        participants: chosenPeople.map((m) => ({ member_id: m.id, value: weights.get(m.id) ?? null })),
      };
    }
    return { group_id: splitGroup.id, split_method: "equal", participants: chosenPeople.map((m) => ({ member_id: m.id, value: null })) };
  };

  const onConfirm = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!amount) {
      setMessage(sameCurrency ? "Type the amount first, like 23.40." : `Type what it cost in ${currency}.`);
      return;
    }
    if (splitting && groups.length === 0) {
      if (!newGroupMe.trim() || guestNames.length === 0) {
        setMessage("Add your name and at least one other name to split with.");
        return;
      }
      if (newGroupMe.trim().length > 60 || guestNames.some((n) => n.length > 60) || guestNames.length > 20) {
        setMessage("Names can be up to 60 characters each, for up to 20 people.");
        return;
      }
      start(async () => {
        const made = await runAction(() =>
          createGroupWithGuests({ name: newGroupName.trim() || "Shared costs", my_name: newGroupMe.trim(), guests: guestNames }),
        );
        if (!made.ok) return setMessage(made.error);
        const input: ConfirmInput = {
          account_id: accountId,
          kind,
          amount_minor: amount,
          occurred_on: date,
          split: {
            group_id: made.data.id,
            split_method: "equal",
            participants: [made.data.my_member_id, ...made.data.guest_ids].map((member_id) => ({ member_id, value: null })),
          },
        };
        if (merchant.trim() !== (p.merchant ?? "")) input.merchant = merchant.trim();
        const result = await runAction(() => confirmProposal(p.id, input));
        if (!result.ok) return setMessage(result.error);
        setDone(true);
        setMessage(`Added ${shown} and split it in ${newGroupName}.`);
        onDone(`Added ${shown} and split it in ${newGroupName}. Only your share counts as your spending.`);
      });
      return;
    }
    const split = splitting ? splitBody() : undefined;
    if (typeof split === "string") {
      setMessage(split);
      return;
    }
    const input: ConfirmInput = { account_id: accountId, kind, amount_minor: amount, occurred_on: date, split };
    if (merchant.trim() !== (p.merchant ?? "")) input.merchant = merchant.trim();
    if (replaceHold && p.replaces_hold && kind === "purchase") input.replace_hold_id = p.replaces_hold.id;
    else if (paysBill && p.pays_bill && (kind === "purchase" || kind === "transfer_out")) {
      input.pays_bill_id = p.pays_bill.id;
      input.pays_bill_due_on = p.pays_bill.due_on; // the date shown, not whatever is due by now
    }
    start(async () => {
      const result = await runAction(() => confirmProposal(p.id, input));
      if (result.ok) {
        const text = split
          ? `Added ${shown}${merchant ? ` at ${merchant}` : ""} and split it with ${splitGroup?.name}. Only your share counts as your spending.`
          : `Added ${shown}${merchant ? ` at ${merchant}` : ""}.`;
        setDone(true);
        setMessage(text);
        onDone(text);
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

      {canSplit && splitOn ? (
        <fieldset className="flex flex-col gap-2 rounded-md border-2 border-current/30 p-3" data-testid="split-panel">
          <legend className="px-1 font-bold">Split it</legend>
          {groups.length === 0 ? (
            <>
              <p className="text-sm">Split with who? This starts a group; you can invite them with a link later.</p>
              <label className="flex flex-col gap-1">
                <span className="text-sm font-bold">Group name</span>
                <input value={newGroupName} onChange={(e) => setNewGroupName(e.target.value)} maxLength={80} className={field} />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-sm font-bold">Your name in the group</span>
                <input value={newGroupMe} onChange={(e) => setNewGroupMe(e.target.value)} maxLength={60} required className={field} />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-sm font-bold">Who else, separated by commas</span>
                <input value={newGroupNames} onChange={(e) => setNewGroupNames(e.target.value)} placeholder="Sam, Priya" className={field} />
              </label>
            </>
          ) : (
            <>
              {suggestion && splitGroupId === suggestion.group_id ? (
                <p className="text-sm">
                  Suggested because {suggestion.because.description} was split in {suggestion.group_name} on {suggestion.because.occurred_on}.
                </p>
              ) : null}
              <label className="flex flex-col gap-1">
                <span className="text-sm font-bold">Group</span>
                <select
                  value={splitGroupId}
                  onChange={(e) => {
                    setSplitGroupId(e.target.value);
                    setSplitPeople(null);
                    setUseLastTime(false);
                  }}
                  className={field}
                >
                  <option value="">Pick a group</option>
                  {groups.map((g) => (
                    <option key={g.id} value={g.id}>{g.name}</option>
                  ))}
                </select>
              </label>
              {splitGroup ? (
                <ul className="flex flex-col gap-1">
                  {splitMembers.map((m) => (
                    <li key={m.id}>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          className="size-5"
                          checked={chosenPeople.some((c) => c.id === m.id)}
                          onChange={(e) => {
                            const next = new Set(chosenPeople.map((c) => c.id));
                            if (e.target.checked) next.add(m.id);
                            else next.delete(m.id);
                            setSplitPeople(next);
                          }}
                        />
                        {m.status === "you" ? "You" : m.display_name}
                      </label>
                    </li>
                  ))}
                </ul>
              ) : null}
              {sameAsLastTime && suggestion ? (
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" className="size-5" checked={useLastTime} onChange={(e) => setUseLastTime(e.target.checked)} />
                  Split it the same way as last time ({suggestion.split_method}); otherwise equally
                </label>
              ) : (
                <p className="text-sm">
                  Split equally{suggestion && suggestion.split_method !== "equal" && splitGroupId === suggestion.group_id ? " (the people changed since last time)" : ""}. For other ways, add it from the group page instead.
                </p>
              )}
            </>
          )}
          <p className="text-sm">You paid, so the others owe you their share. Only your share counts as your spending.</p>
        </fieldset>
      ) : null}

      <div className="flex flex-wrap gap-3">
        <button type="submit" disabled={busy} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
          {busy
            ? "Saving..."
            : splitting && shown
              ? groups.length === 0
                ? `Start the group and split ${shown}${splitCount > 1 ? ` ${splitCount} ways` : ""}`
                : `Add ${shown} and split it${splitGroup ? ` with ${splitGroup.name}` : ""}${splitCount > 1 ? ` (${splitCount} ways)` : ""}`
              : actionLabel(kind, pendingHold, shown, paysBill && p.pays_bill && (kind === "purchase" || kind === "transfer_out") ? p.pays_bill.name : null)}
        </button>
        {canSplit ? (
          <button
            type="button"
            onClick={() => setSplitOn(!splitOn)}
            aria-expanded={splitOn}
            disabled={busy}
            className="rounded-md border-2 border-current px-4 py-3 font-bold disabled:opacity-60"
          >
            {splitOn ? "Don't split" : suggestion ? `Split with ${suggestion.group_name}` : "Split"}
          </button>
        ) : null}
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
