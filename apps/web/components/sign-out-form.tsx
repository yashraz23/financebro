"use client";

import { clearInvite } from "@/lib/invite-stash";

// Signing out also forgets any invite link this browser was holding (the next person on a shared
// device must not see it).
export function SignOutForm() {
  return (
    <form action="/auth/signout" method="post" onSubmit={() => clearInvite()}>
      <button type="submit" className="rounded-md border-2 border-current px-4 py-2 font-bold">
        Sign out
      </button>
    </form>
  );
}
