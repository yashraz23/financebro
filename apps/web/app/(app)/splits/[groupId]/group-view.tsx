"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, useTransition } from "react";
import { Amounts } from "@/components/amounts";
import type { Account, Group, GroupExpense, GroupSettlement } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";
import {
  deleteExpense,
  deleteGroup,
  deleteSettlement,
  disputeSettlement,
  leaveGroup,
  stopRepeat,
  updateGroup,
  withdrawDispute,
} from "../actions";
import { FREQ_LABEL, KIND_LABEL, METHOD_LABEL, myBalanceWords, netWords } from "../words";
import { ExpenseForm } from "./expense-form";
import { History } from "./history";
import { Members } from "./members";
import { SettleForm } from "./settle-form";

type Panel = { kind: "add" } | { kind: "edit"; expense: GroupExpense } | { kind: "settle" } | null;

const button = "rounded-md border-2 border-current px-3 py-2 text-sm font-bold disabled:opacity-60";
const linkButton = "rounded px-1 py-1 text-sm underline underline-offset-4 disabled:opacity-60";

export function GroupView({ group, accounts }: { group: Group; accounts: Account[] }) {
  const router = useRouter();
  const [panel, setPanel] = useState<Panel>(null);
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  const names = Object.fromEntries(group.members.map((m) => [m.id, m.status === "you" ? "You" : m.display_name]));
  const plainName = (id: string) => group.members.find((m) => m.id === id)?.display_name ?? "Someone";
  const me = group.my_member_id;

  // Two phones look at the same group: coming back to the app (the tab becoming visible again)
  // fetches the latest.
  useEffect(() => {
    const again = () => {
      if (document.visibilityState === "visible") router.refresh();
    };
    document.addEventListener("visibilitychange", again);
    return () => document.removeEventListener("visibilitychange", again);
  }, [router]);

  const act = (run: () => Promise<{ ok: boolean; error?: string }>, done: string) =>
    start(async () => {
      const r = await runAction(run as () => Promise<{ ok: true; data: unknown } | { ok: false; error: string }>);
      setMessage(r.ok ? done : r.error);
    });

  const disputed = group.settlements.filter((s) => s.status === "disputed");
  const nothingYet = group.expenses.length === 0 && group.settlements.length === 0;
  const onlyMe = group.members.length === 1;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-1">
        <h1 className="text-2xl font-bold">{group.name}</h1>
        <p className="text-sm">
          {KIND_LABEL[group.kind]} · {group.members.length} {group.members.length === 1 ? "person" : "people"}
          {group.simplify_debts ? " · Simplify debts is on" : ""}
        </p>
      </header>

      <section aria-labelledby="my-balance" className="flex flex-col gap-2 rounded-md bg-card p-4" data-testid="my-balance">
        <h2 id="my-balance" className="font-bold">Your balance</h2>
        {group.balances.length === 0 ? (
          <p>Nothing added yet.</p>
        ) : (
          group.balances.map((b) => {
            const mine = b.nets.find((n) => n.member_id === me)?.net_minor ?? 0;
            const myDebts = b.debts.filter((d) => d.from_member_id === me || d.to_member_id === me);
            return (
              <div key={b.currency} className="flex flex-col gap-1">
                <p className="text-lg font-bold">
                  <Amounts
                    text={
                      b.settled
                        ? `All settled up in ${b.currency}`
                        : mine === 0 && myDebts.length === 0
                          ? `You're settled up in ${b.currency}`
                          : myBalanceWords(mine, b.currency, myDebts.length > 0)
                    }
                  />
                </p>
                <ul className="text-sm">
                  {myDebts.map((d) => (
                    <li key={`${d.from_member_id}-${d.to_member_id}`}>
                      {d.from_member_id === me
                        ? `You owe ${plainName(d.to_member_id)} ${formatMinor(d.amount_minor, b.currency)}`
                        : `${plainName(d.from_member_id)} owes you ${formatMinor(d.amount_minor, b.currency)}`}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })
        )}
        {disputed.length > 0 && (
          <p className="text-sm">
            {disputed.length === 1 ? "1 payment is" : `${disputed.length} payments are`} disputed and not counted until
            you agree.
          </p>
        )}
        <div className="flex flex-wrap gap-2 pt-1">
          <button
            type="button"
            className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt"
            onClick={() => setPanel(panel?.kind === "add" ? null : { kind: "add" })}
            aria-expanded={panel?.kind === "add"}
          >
            Add an expense
          </button>
          {!onlyMe && (
            <button
              type="button"
              className="rounded-md border-2 border-current px-4 py-3 font-bold"
              onClick={() => setPanel(panel?.kind === "settle" ? null : { kind: "settle" })}
              aria-expanded={panel?.kind === "settle"}
            >
              Settle up
            </button>
          )}
        </div>
      </section>

      {panel?.kind === "add" && (
        <ExpenseForm group={group} accounts={accounts} onDone={(text) => { setPanel(null); setMessage(text); }} />
      )}
      {panel?.kind === "edit" && (
        <ExpenseForm
          group={group}
          accounts={accounts}
          expense={panel.expense}
          onDone={(text) => { setPanel(null); setMessage(text); }}
        />
      )}
      {panel?.kind === "settle" && <SettleForm group={group} onDone={(text) => { setPanel(null); setMessage(text); }} />}

      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="group-message">{message}</p>

      {onlyMe && (
        <section className="rounded-md border-2 border-dashed border-current/40 p-4">
          <h2 className="font-bold">Who do you share with?</h2>
          <p className="text-sm">Add their names below. You can split costs with them right away and invite them later.</p>
        </section>
      )}

      {group.balances.length > 0 && !onlyMe && (
        <section aria-labelledby="everyone" className="flex flex-col gap-2">
          <h2 id="everyone" className="text-lg font-bold">Everyone&apos;s balance</h2>
          {group.balances.map((b) => (
            <div key={b.currency} className="rounded-md bg-card p-3" data-testid="everyone-balance">
              <ul>
                {b.nets.map((n) => (
                  <li key={n.member_id} className="flex justify-between gap-2">
                    <span>{plainName(n.member_id)}</span>
                    <span>
                      <Amounts text={netWords(n.net_minor, b.currency)} />
                    </span>
                  </li>
                ))}
              </ul>
              {b.even && !b.settled && (
                <p className="mt-2 text-sm">
                  Everyone is even overall.{" "}
                  {group.is_owner
                    ? "Turning on Simplify debts (in the group settings) would clear these payments."
                    : "An owner can turn on Simplify debts to clear these payments."}
                </p>
              )}
              {b.debts.length > 0 && (
                <>
                  <h3 className="mt-2 text-sm font-bold">{group.simplify_debts ? "Simplified payments" : "Who pays whom"}</h3>
                  <ul className="text-sm">
                    {b.debts.map((d) => (
                      <li key={`${d.from_member_id}-${d.to_member_id}`}>
                        {plainName(d.from_member_id)} pays {plainName(d.to_member_id)} {formatMinor(d.amount_minor, b.currency)}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          ))}
        </section>
      )}

      <section aria-labelledby="expenses" className="flex flex-col gap-2">
        <h2 id="expenses" className="text-lg font-bold">Expenses</h2>
        {group.expenses.length === 0 ? (
          <p className="text-sm">{nothingYet ? "No expenses yet. Add the first one above." : "No expenses right now."}</p>
        ) : (
          <ul className="flex flex-col gap-2" data-testid="expenses">
            {group.expenses.map((e) => (
              <ExpenseRow
                key={e.id}
                expense={e}
                names={names}
                pending={pending}
                onEdit={() => setPanel({ kind: "edit", expense: e })}
                onDelete={() =>
                  start(async () => {
                    const r = await runAction(() => deleteExpense(e.id));
                    setMessage(
                      r.ok
                        ? `Deleted ${e.description}.` +
                            (r.data.linked_purchase_counts_in_full
                              ? ` Your own ${formatMinor(Math.abs(e.total_minor), e.currency)} purchase stays and now counts in full in your spending.`
                              : "")
                        : r.error,
                    );
                  })
                }
              />
            ))}
          </ul>
        )}
      </section>

      {group.settlements.length > 0 && (
        <section aria-labelledby="payments" className="flex flex-col gap-2">
          <h2 id="payments" className="text-lg font-bold">Payments</h2>
          <ul className="flex flex-col gap-2" data-testid="payments">
            {group.settlements.map((s) => (
              <PaymentRow
                key={s.id}
                payment={s}
                plainName={plainName}
                pending={pending}
                onDispute={() => act(() => disputeSettlement(s.id), "Marked as disputed. It isn't counted until you agree.")}
                onWithdraw={() => act(() => withdrawDispute(s.id), "Dispute withdrawn. The payment counts again.")}
                onDelete={() => act(() => deleteSettlement(s.id), "Payment deleted.")}
              />
            ))}
          </ul>
        </section>
      )}

      {group.repeats.length > 0 && (
        <section aria-labelledby="repeats" className="flex flex-col gap-2">
          <h2 id="repeats" className="text-lg font-bold">Repeating bills</h2>
          <ul className="flex flex-col gap-2">
            {group.repeats.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-card px-4 py-3">
                <span>
                  <strong>{r.description}</strong>{" "}
                  <span className="text-sm">
                    · {formatMinor(r.total_minor, r.currency)} {FREQ_LABEL[r.freq]} from {r.anchor_date} · paid by {plainName(r.payer_member_id)}
                  </span>
                </span>
                {r.can_stop && (
                  <button type="button" className={linkButton} disabled={pending} onClick={() => act(() => stopRepeat(r.id), `Stopped ${r.description}. What was already added stays.`)}>
                    Stop {r.description}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <Members group={group} />

      <History group={group} />

      <section aria-labelledby="settings" className="flex flex-col gap-3 rounded-md bg-card p-4">
        <h2 id="settings" className="text-lg font-bold">Group settings</h2>
        {group.is_owner && (group.members.length >= 3 || group.simplify_debts) && (
          <label className="flex items-start gap-2">
            <input
              type="checkbox"
              className="mt-1 size-5"
              checked={group.simplify_debts}
              disabled={pending}
              onChange={(ev) =>
                act(
                  () => updateGroup(group.id, { simplify_debts: ev.target.checked }),
                  ev.target.checked ? "Simplify debts is on." : "Simplify debts is off.",
                )
              }
            />
            <span>
              <span className="font-bold">Simplify debts:</span> match the biggest debts first. Everyone still ends up
              even; who pays whom may change.
            </span>
          </label>
        )}
        {group.is_owner && (
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(ev) => {
              ev.preventDefault();
              const name = String(new FormData(ev.currentTarget).get("name") ?? "").trim();
              act(() => updateGroup(group.id, { name }), `Renamed the group to ${name}.`);
            }}
          >
            <label className="flex flex-col gap-1">
              <span className="text-sm font-bold">Group name</span>
              <input name="name" defaultValue={group.name} required maxLength={80} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
            </label>
            <button type="submit" className={button} disabled={pending}>Rename the group</button>
          </form>
        )}
        <LeaveOrDelete group={group} />
      </section>
    </div>
  );
}

function ExpenseRow({
  expense: e,
  names,
  pending,
  onEdit,
  onDelete,
}: {
  expense: GroupExpense;
  names: Record<string, string>;
  pending: boolean;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const effect = e.my_effect_minor;
  const total = formatMinor(Math.abs(e.total_minor), e.currency);
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex flex-col gap-1 rounded-md bg-card px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <span>
          <strong>{e.description}</strong>
          {e.total_minor < 0 && <span className="text-sm"> · money back</span>}
          {e.repeat && <span className="text-sm"> · repeats</span>}
          <br />
          <span className="text-sm">
            {e.occurred_on} · {names[e.payer_member_id] === "You" ? "You paid" : `${names[e.payer_member_id] ?? "Someone"} paid`} {total} ·{" "}
            {METHOD_LABEL[e.split_method].toLowerCase()}
          </span>
        </span>
        <span className="text-sm font-bold">
          <Amounts
            text={effect > 0 ? `You lent ${formatMinor(effect, e.currency)}` : effect < 0 ? `You owe ${formatMinor(-effect, e.currency)}` : "Not involved"}
          />
        </span>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer underline underline-offset-4">Who owes what</summary>
        <ul>
          {e.shares.map((s) => (
            <li key={s.member_id}>
              {names[s.member_id] ?? "Someone"}: {formatMinor(Math.abs(s.amount_minor), e.currency)}
            </li>
          ))}
        </ul>
        {e.added_by_member_id && <p>Added by {names[e.added_by_member_id] ?? "a former member"}</p>}
      </details>
      {e.can_edit && !confirming && (
        <div className="flex gap-3">
          <button type="button" className={linkButton} disabled={pending} onClick={onEdit}>Change {e.description}</button>
          <button type="button" className={linkButton} disabled={pending} onClick={() => setConfirming(true)}>Delete {e.description}</button>
        </div>
      )}
      {confirming && (
        <div className="flex flex-col gap-2 rounded-md border-2 border-current p-3" role="group" aria-label={`Confirm deleting ${e.description}`}>
          <p>Delete {e.description} ({total}) for everyone in the group? It can&apos;t be undone; it stays in the history.</p>
          <div className="flex gap-3">
            <button type="button" className="rounded-md border-2 border-current px-3 py-2 text-sm font-bold" disabled={pending} onClick={() => { setConfirming(false); onDelete(); }}>
              Delete {e.description} for good
            </button>
            <button type="button" className={linkButton} onClick={() => setConfirming(false)}>Keep it</button>
          </div>
        </div>
      )}
    </li>
  );
}

function PaymentRow({
  payment: s,
  plainName,
  pending,
  onDispute,
  onWithdraw,
  onDelete,
}: {
  payment: GroupSettlement;
  plainName: (id: string) => string;
  pending: boolean;
  onDispute: () => void;
  onWithdraw: () => void;
  onDelete: () => void;
}) {
  const amount = formatMinor(s.amount_minor, s.currency);
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex flex-col gap-1 rounded-md bg-card px-4 py-3">
      <span>
        <strong>
          {plainName(s.from_member_id)} paid {plainName(s.to_member_id)} {amount}
        </strong>
        <span className="text-sm">
          {" "}
          · {s.occurred_on}
          {s.method_note ? ` · ${s.method_note}` : ""}
          {s.recorded_by_member_id ? ` · recorded by ${plainName(s.recorded_by_member_id)}` : ""}
        </span>
      </span>
      {s.status === "disputed" && (
        <p className="flex items-center gap-2 text-sm font-bold" data-testid="disputed">
          <span aria-hidden className="inline-block size-2.5 bg-trouble" />
          Disputed by {s.disputed_by_member_id ? plainName(s.disputed_by_member_id) : "someone"}: not counted until you agree
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        {s.can_dispute && (
          <button type="button" className={linkButton} disabled={pending} onClick={onDispute}>
            This {amount} payment didn&apos;t happen
          </button>
        )}
        {s.can_withdraw && (
          <button type="button" className={linkButton} disabled={pending} onClick={onWithdraw}>
            Withdraw my dispute
          </button>
        )}
        {s.can_delete && !confirming && (
          <button type="button" className={linkButton} disabled={pending} onClick={() => setConfirming(true)}>
            Delete this payment
          </button>
        )}
      </div>
      {confirming && (
        <div className="flex flex-col gap-2 rounded-md border-2 border-current p-3" role="group" aria-label="Confirm deleting this payment">
          <p>Delete this {amount} payment for everyone? It can&apos;t be undone; it stays in the history.</p>
          <div className="flex gap-3">
            <button type="button" className="rounded-md border-2 border-current px-3 py-2 text-sm font-bold" disabled={pending} onClick={() => { setConfirming(false); onDelete(); }}>
              Delete this payment for good
            </button>
            <button type="button" className={linkButton} onClick={() => setConfirming(false)}>Keep it</button>
          </div>
        </div>
      )}
    </li>
  );
}

function LeaveOrDelete({ group }: { group: Group }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [confirming, setConfirming] = useState<"leave" | "delete" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const othersSignedIn = group.members.some((m) => m.status === "joined");
  const me = group.my_member_id;
  const name = (id: string) => group.members.find((m) => m.id === id)?.display_name ?? "someone";
  // What the user still pays or gets, as listed on the page (with Simplify off a net of 0 can
  // still leave payments).
  const open = group.balances.flatMap((b) =>
    b.debts
      .filter((d) => d.from_member_id === me || d.to_member_id === me)
      .map((d) =>
        d.from_member_id === me
          ? `owe ${name(d.to_member_id)} ${formatMinor(d.amount_minor, b.currency)}`
          : `are owed ${formatMinor(d.amount_minor, b.currency)} by ${name(d.from_member_id)}`,
      ),
  );

  const run = (what: "leave" | "delete") =>
    start(async () => {
      const r = await runAction(() => (what === "leave" ? leaveGroup(group.id) : deleteGroup(group.id)));
      if (!r.ok) {
        setMessage(r.error);
        setConfirming(null);
        return;
      }
      router.push("/splits");
      router.refresh();
    });

  return (
    <div className="flex flex-col gap-2">
      {confirming === null && (
        <div className="flex flex-wrap gap-2">
          {othersSignedIn && (
            <button type="button" className={button} onClick={() => setConfirming("leave")}>
              Leave {group.name}
            </button>
          )}
          {group.is_owner && !othersSignedIn && (
            <button type="button" className={button} onClick={() => setConfirming("delete")}>
              Delete {group.name}
            </button>
          )}
        </div>
      )}
      {confirming === "leave" && (
        <div className="flex flex-col gap-2 rounded-md border-2 border-current p-3" role="group" aria-label="Confirm leaving">
          <p>
            {open.length > 0 ? `You still ${open.join(", and ")} in ${group.name}. It stays on the group under your name. ` : ""}
            You won&apos;t see {group.name} anymore. Your own purchases stay in your spending, counted in full.
          </p>
          <div className="flex gap-2">
            <button type="button" className={button} disabled={pending} onClick={() => run("leave")}>Leave {group.name}</button>
            <button type="button" className={linkButton} onClick={() => setConfirming(null)}>Stay in the group</button>
          </div>
        </div>
      )}
      {confirming === "delete" && (
        <div className="flex flex-col gap-2 rounded-md border-2 border-current p-3" role="group" aria-label="Confirm deleting">
          <p>This deletes {group.name} and everything in it, including its history. It can&apos;t be undone.</p>
          <div className="flex gap-2">
            <button type="button" className={button} disabled={pending} onClick={() => run("delete")}>Delete {group.name} for good</button>
            <button type="button" className={linkButton} onClick={() => setConfirming(null)}>Keep it</button>
          </div>
        </div>
      )}
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </div>
  );
}
