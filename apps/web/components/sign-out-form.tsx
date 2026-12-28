"use client";

import { useRef } from "react";
import { forgetDevice } from "@/app/(app)/more/notifications/actions";
import { clearInvite } from "@/lib/invite-stash";

// Signing out forgets any invite link this browser was holding, and stops this device getting
// the user's notifications (the next person on a shared device must see neither).
export function SignOutForm() {
  const form = useRef<HTMLFormElement>(null);
  return (
    <form
      ref={form}
      action="/auth/signout"
      method="post"
      onSubmit={(e) => {
        clearInvite();
        if (!("serviceWorker" in navigator)) return;
        e.preventDefault();
        void (async () => {
          try {
            const reg = await navigator.serviceWorker.getRegistration();
            const sub = await reg?.pushManager.getSubscription();
            if (sub) {
              await forgetDevice(sub.endpoint).catch(() => undefined);
              await sub.unsubscribe().catch(() => undefined);
            }
          } finally {
            form.current?.submit();
          }
        })();
      }}
    >
      <button type="submit" className="rounded-md border-2 border-current px-4 py-2 font-bold">
        Sign out
      </button>
    </form>
  );
}
