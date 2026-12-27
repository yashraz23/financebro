"use client";

import type { Activity, ExpenseSnapshot, Group } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { FREQ_LABEL, METHOD_LABEL } from "../words";

// SPEC §7.2: edits and deletes are logged and visible to the group. Entries are written by the
// database itself, so this only puts them into words; amounts are formatted, never computed.
export function History({ group }: { group: Group }) {
  if (group.activity.length === 0) return null;
  const name = (id: string | null | undefined, fallback = "Someone") => {
    if (!id) return fallback;
    const m = group.members.find((x) => x.id === id);
    if (!m) return "A former member";
    return m.status === "you" ? "You" : m.display_name;
  };
  return (
    <section aria-labelledby="history" className="flex flex-col gap-2">
      <h2 id="history" className="text-lg font-bold">History</h2>
      <details>
        <summary className="cursor-pointer underline underline-offset-4">Show the latest {group.activity.length} changes</summary>
        <ol className="mt-2 flex flex-col gap-2" data-testid="history">
          {group.activity.map((a) => (
            <li key={a.id} className="rounded-md bg-card px-4 py-2 text-sm">
              <span className="font-mono">{a.at.slice(0, 10)}</span> {describe(a, name)}
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}

type Namer = (id: string | null | undefined, fallback?: string) => string;

function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function money(minor: unknown, currency: unknown): string {
  return typeof minor === "number" && typeof currency === "string" ? formatMinor(Math.abs(minor), currency) : "";
}

function describe(a: Activity, name: Namer): string {
  const s = a.snapshot;
  const who = a.action === "repeat_posted" ? "" : name(a.actor_member_id);
  switch (a.action) {
    case "group_created":
      return `${name(a.member_id)} started the group.`;
    case "group_renamed":
      return `${who} renamed the group from ${str(s.from)} to ${str(s.to)}.`;
    case "simplify_on":
      return `${who} turned on Simplify debts.`;
    case "simplify_off":
      return `${who} turned off Simplify debts.`;
    case "member_added":
      return `${who} added ${str(s.display_name)}.`;
    case "member_joined":
      return `${str(s.display_name)} joined.`;
    case "member_left":
      return `${str(s.display_name)} left.`;
    case "member_removed":
      return `${who} removed ${str(s.display_name)}.`;
    case "member_renamed":
      return `${who} renamed ${str(s.from)} to ${str(s.to)}.`;
    case "member_role":
      return `${who} made ${name(a.member_id)} ${s.to === "owner" ? "an owner" : "a member"}.`;
    case "member_deleted":
      return `${who} took ${str(s.display_name)} out of the group.`;
    case "expense_added":
      return `${who} added ${str(s.description)} (${money(s.total_minor, s.currency)}).`;
    case "repeat_posted":
      return `${str(s.description)} (${money(s.total_minor, s.currency)}) was added automatically, as it repeats.`;
    case "expense_deleted":
      return `${who} deleted ${str(s.description)} (${money(s.total_minor, s.currency)}).`;
    case "expense_edited":
      return `${who} changed ${str(s.description)}: ${changes(a.previous, s as unknown as ExpenseSnapshot, name)}.`;
    case "settlement_recorded":
      return `${who} recorded ${name(str(s.from_member_id))} paying ${name(str(s.to_member_id))} ${money(s.amount_minor, s.currency)}.`;
    case "settlement_disputed":
      return `${who} disputed ${name(str(s.from_member_id))} paying ${name(str(s.to_member_id))} ${money(s.amount_minor, s.currency)}.`;
    case "settlement_undisputed":
      return `${who} withdrew the dispute on ${name(str(s.from_member_id))} paying ${money(s.amount_minor, s.currency)}.`;
    case "settlement_deleted":
      return `${who} deleted the payment of ${money(s.amount_minor, s.currency)} from ${name(str(s.from_member_id))}.`;
    case "repeat_added":
      return `${who} set up ${str(s.description)} (${money(s.total_minor, s.currency)}) ${FREQ_LABEL[s.freq as keyof typeof FREQ_LABEL] ?? ""}.`;
    case "repeat_stopped":
      if (s.reason === "member_left") return `${str(s.description)} stopped because ${str(s.display_name)} left.`;
      if (s.reason === "member_removed") return `${str(s.description)} stopped because ${str(s.display_name)} was removed.`;
      return `${who} stopped ${str(s.description)}.`;
  }
}

function changes(before: ExpenseSnapshot | null, after: ExpenseSnapshot, name: Namer): string {
  if (!before) return "details changed";
  const out: string[] = [];
  if (before.description !== after.description) out.push(`name was ${before.description}`);
  if (before.total_minor !== after.total_minor) {
    out.push(`total ${money(before.total_minor, before.currency)} → ${money(after.total_minor, after.currency)}`);
  }
  if (before.occurred_on !== after.occurred_on) out.push(`date ${before.occurred_on} → ${after.occurred_on}`);
  if (before.payer_member_id !== after.payer_member_id) {
    out.push(`paid by ${name(before.payer_member_id)} → ${name(after.payer_member_id)}`);
  }
  if (before.split_method !== after.split_method) {
    out.push(`split ${METHOD_LABEL[before.split_method].toLowerCase()} → ${METHOD_LABEL[after.split_method].toLowerCase()}`);
  }
  const shares = (x: ExpenseSnapshot) => JSON.stringify(x.shares.map((sh) => [sh.member_id, sh.amount_minor]));
  if (shares(before) !== shares(after)) {
    const parts = after.shares.map((sh) => `${name(sh.member_id)} ${money(sh.amount_minor, after.currency)}`);
    out.push(`shares now ${parts.join(", ")}`);
  }
  return out.length ? out.join("; ") : "nothing that shows changed";
}
