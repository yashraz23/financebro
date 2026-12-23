"use server";

// Splits actions (SPEC §7.2). Each calls the API as the signed-in user; the API and row-level
// security decide what they may do. Ids are encoded into paths; nothing here does money math.
import { refresh } from "next/cache";
import { apiDeleteFor, apiGet, apiPatch, apiPost, type InvitePreview, type SplitMethod } from "@/lib/api";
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

/** A group plus guests in one go (the Inbox's "Split with who?" and the setup card). */
export async function createGroupWithGuests(input: {
  name: string;
  my_name: string;
  guests: string[];
}): Promise<ActionResult<{ id: string; my_member_id: string; guest_ids: string[] }>> {
  return mutate(async (t) => {
    const group = await apiPost<{ id: string }>("/groups", t, { name: input.name, kind: "other", my_name: input.my_name });
    const guest_ids: string[] = [];
    for (const name of input.guests) {
      guest_ids.push((await apiPost<{ id: string }>(`/groups/${id(group.id)}/members`, t, { display_name: name })).id);
    }
    const detail = await apiGet<{ my_member_id: string }>(`/groups/${id(group.id)}`, t);
    return { id: group.id, my_member_id: detail.my_member_id, guest_ids };
  });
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

// The invite token travels only in request bodies, never in a URL (it isn't logged anywhere).
export async function previewInvite(token: string): Promise<ActionResult<InvitePreview>> {
  return withSession((t) => apiPost<InvitePreview>("/invites/preview", t, { token }));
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
