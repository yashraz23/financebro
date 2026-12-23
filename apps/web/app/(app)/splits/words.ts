// Everyday words for balances (SPEC §8). Amounts come from the API; this only formats them.
import type { GroupKind } from "@/lib/api";
import { formatMinor } from "@/lib/money";

/** A user's own net: "You're owed $30.00" / "You owe $30.00" / "Settled up". With Simplify off a
 * net of 0 can still leave payments to make ("open"), so that is never called settled. */
export function myBalanceWords(net: number, currency: string, open = false): string {
  if (net > 0) return `You're owed ${formatMinor(net, currency)}`;
  if (net < 0) return `You owe ${formatMinor(-net, currency)}`;
  return open ? `Even overall in ${currency}, with payments still open` : `Settled up in ${currency}`;
}

/** Anyone's net, neutral: "gets back $30.00" / "owes $30.00" / "settled up". */
export function netWords(net: number, currency: string): string {
  if (net > 0) return `gets back ${formatMinor(net, currency)}`;
  if (net < 0) return `owes ${formatMinor(-net, currency)}`;
  return "settled up";
}

export const KIND_LABEL: Record<GroupKind, string> = {
  roommates: "Roommates",
  couple: "Couple",
  family: "Family",
  trip: "Trip",
  event: "Event",
  other: "Group",
};

export const METHOD_LABEL = {
  equal: "Equally",
  exact: "Exact amounts",
  percent: "Percentages",
  shares: "Shares",
} as const;

export const FREQ_LABEL = { weekly: "every week", biweekly: "every 2 weeks", monthly: "every month" } as const;
