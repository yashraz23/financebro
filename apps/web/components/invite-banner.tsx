"use client";

import { useSyncExternalStore } from "react";
import { readInvite } from "@/lib/invite-stash";

const noop = () => () => {};

// On the login page: says why the person is here when they came from an invite link.
export function InviteBanner() {
  const invited = useSyncExternalStore(noop, () => readInvite() !== null, () => false);
  if (!invited) return null;
  return (
    <p className="rounded-md border-2 border-sign-yellow bg-card p-3" data-testid="invite-banner">
      You&apos;ve been invited to share costs. Sign in, or create an account, and you&apos;ll go straight back to the
      invite.
    </p>
  );
}
