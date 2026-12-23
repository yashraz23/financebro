"use server";

// Splits actions (SPEC §7.2). Each calls the API as the signed-in user; the API and row-level
// security decide what they may do. Ids are encoded into paths; nothing here does money math.
import { refresh } from "next/cache";
import { ApiError, apiDeleteFor, apiPatch, apiPost, type InvitePreview, type SplitMethod } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { withSession, type ActionResult } from "@/lib/with-session";

const id = encodeURIComponent;

async function mutate<T>(run: (token: string) => Promise<T>): Promise<ActionResult<T>> {
  const result = await withSession(run);
  if (result.ok) refresh();
  return result;
}

export async function createGroup(input: {
  name: string;
  kind: string;
  my_name: string;
}): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>("/groups", t, input));
}

/** A group plus guests in one request: the API creates them in one transaction, so a bad name
 * leaves nothing behind (the Inbox's "Split with who?"). */
export async function createGroupWithGuests(input: {
  name: string;
  my_name: string;
  guests: string[];
}): Promise<ActionResult<{ id: string; my_member_id: string; guest_ids: string[] }>> {
  return mutate((t) =>
    apiPost<{ id: string; my_member_id: string; guest_ids: string[] }>("/groups", t, {
      name: input.name,
      kind: "other",
      my_name: input.my_name,
      guests: input.guests,
    }),
  );
}

export async function updateGroup(
  groupId: string,
  input: { name?: string; simplify_debts?: boolean },
): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPatch(`/groups/${id(groupId)}`, t, input));
}

export async function deleteGroup(groupId: string): Promise<ActionResult<unknown>> {
  return withSession((t) => apiDeleteFor(`/groups/${id(groupId)}`, t));
}

export async function leaveGroup(groupId: string): Promise<ActionResult<unknown>> {
  return withSession((t) => apiPost(`/groups/${id(groupId)}/leave`, t, {}));
}

export async function addGuest(groupId: string, displayName: string): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>(`/groups/${id(groupId)}/members`, t, { display_name: displayName }));
}

export async function updateMember(
  groupId: string,
  memberId: string,
  input: { display_name?: string; role?: "owner" | "member" },
): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPatch(`/groups/${id(groupId)}/members/${id(memberId)}`, t, input));
}

export async function deleteGuest(groupId: string, memberId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiDeleteFor(`/groups/${id(groupId)}/members/${id(memberId)}`, t));
}

export async function removeMember(groupId: string, memberId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/groups/${id(groupId)}/members/${id(memberId)}/remove`, t, {}));
}

export async function makeInvite(
  groupId: string,
  memberId: string,
): Promise<ActionResult<{ token: string; expires_at: string }>> {
  return mutate((t) =>
    apiPost<{ token: string; expires_at: string }>(`/groups/${id(groupId)}/members/${id(memberId)}/invite`, t, {}),
  );
}

export async function revokeInvite(groupId: string, memberId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/groups/${id(groupId)}/members/${id(memberId)}/invite/revoke`, t, {}));
}

export type PreviewOutcome =
  | { kind: "preview"; preview: InvitePreview }
  | { kind: "final"; message: string } // the link is invalid or no longer works: forget it
  | { kind: "retry"; message: string } // waking up or offline: keep it and try again
  | { kind: "signin" }; // the session ended: keep it and sign in again

// The invite token travels only in request bodies, never in a URL (it isn't logged anywhere).
export async function previewInvite(token: string): Promise<PreviewOutcome> {
  const session = await getSignedIn();
  if (!session) return { kind: "signin" };
  try {
    return { kind: "preview", preview: await apiPost<InvitePreview>("/invites/preview", session.accessToken, { token }) };
  } catch (error) {
    if (error instanceof ApiError && (error.status === 404 || error.status === 410)) {
      return { kind: "final", message: error.message };
    }
    return { kind: "retry", message: error instanceof ApiError ? error.message : "Something went wrong." };
  }
}

export async function claimInvite(token: string, ageConfirmed: boolean): Promise<ActionResult<{ group_id: string }>> {
  return withSession((t) => apiPost<{ group_id: string }>("/invites/claim", t, { token, age_confirmed: ageConfirmed }));
}

export type ExpenseBody = {
  description: string;
  total_minor: number;
  refund: boolean;
  currency: string;
  payer_member_id: string;
  split_method: SplitMethod;
  participants: { member_id: string; value: number | null }[];
  occurred_on: string;
};

export async function addExpense(
  groupId: string,
  body: ExpenseBody & { record_on_account_id?: string },
): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>(`/groups/${id(groupId)}/expenses`, t, body));
}

export async function editExpense(
  expenseId: string,
  body: ExpenseBody,
): Promise<ActionResult<{ id: string; linked_purchase_updated: boolean }>> {
  return mutate((t) =>
    apiPatch<{ id: string; linked_purchase_updated: boolean }>(`/expenses/${id(expenseId)}`, t, body),
  );
}

export async function deleteExpense(
  expenseId: string,
): Promise<ActionResult<{ linked_purchase_counts_in_full: boolean }>> {
  return mutate((t) => apiDeleteFor<{ linked_purchase_counts_in_full: boolean }>(`/expenses/${id(expenseId)}`, t));
}

export async function addRepeat(
  groupId: string,
  body: ExpenseBody & { freq: "weekly" | "biweekly" | "monthly" },
): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>(`/groups/${id(groupId)}/repeats`, t, body));
}

export async function stopRepeat(repeatId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/repeats/${id(repeatId)}/stop`, t, {}));
}

/** The shares a split would give. The API computes them; the page only shows them. */
export async function previewSplit(input: {
  total_minor: number;
  refund: boolean;
  split_method: SplitMethod;
  values: (number | null)[];
}): Promise<ActionResult<{ shares: number[] }>> {
  return withSession((t) => apiPost<{ shares: number[] }>("/splits/preview", t, input));
}

export async function recordSettlement(
  groupId: string,
  body: {
    from_member_id: string;
    to_member_id: string;
    amount_minor: number;
    currency: string;
    occurred_on: string;
    method_note: string | null;
  },
): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>(`/groups/${id(groupId)}/settlements`, t, body));
}

export async function disputeSettlement(settlementId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/settlements/${id(settlementId)}/dispute`, t, {}));
}

export async function withdrawDispute(settlementId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/settlements/${id(settlementId)}/withdraw-dispute`, t, {}));
}

export async function deleteSettlement(settlementId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiDeleteFor(`/settlements/${id(settlementId)}`, t));
}
