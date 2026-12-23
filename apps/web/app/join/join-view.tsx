"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore, useTransition, type FormEvent } from "react";
import { claimInvite, previewInvite, type PreviewOutcome } from "@/app/(app)/splits/actions";
import { clearInvite, readInvite, stashInvite, TOKEN_RE } from "@/lib/invite-stash";
import { runAction } from "@/lib/run-action";

const EVENT = "invite-stashed";

function subscribe(onChange: () => void) {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("hashchange", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("hashchange", onChange);
  };
}

function currentToken(): string | null {
  const fromHash = window.location.hash.slice(1);
  return TOKEN_RE.test(fromHash) ? fromHash : readInvite();
}

export function JoinView({ signedIn }: { signedIn: boolean }) {
  const router = useRouter();
  const stored = useSyncExternalStore(subscribe, currentToken, () => null);
  const [loaded, setLoaded] = useState<{ token: string; outcome: PreviewOutcome } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [forgotten, setForgotten] = useState<string | null>(null); // the token the user dismissed
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  // The token stays on screen once read, even after the stash is cleared for a final answer.
  const seen = stored ?? loaded?.token ?? null;
  const token = seen !== null && seen === forgotten ? null : seen;

  // Keep the invite for after sign-in, and take the token out of the address bar and history:
  // on load, and whenever another invite link opens in this tab.
  useEffect(() => {
    const take = () => {
      const fromHash = window.location.hash.slice(1);
      if (TOKEN_RE.test(fromHash)) {
        stashInvite(fromHash);
        window.history.replaceState(null, "", "/join");
        window.dispatchEvent(new Event(EVENT));
      }
    };
    take();
    // Opening a link again (even one the user said wasn't for them) counts as a new open.
    const reopened = () => {
      if (TOKEN_RE.test(window.location.hash.slice(1))) setForgotten(null);
      take();
    };
    window.addEventListener("hashchange", reopened);
    return () => window.removeEventListener("hashchange", reopened);
  }, []);

  useEffect(() => {
    if (!signedIn || stored === null) return;
    let cancelled = false;
    void previewInvite(stored)
      .catch((): PreviewOutcome => ({
        kind: "retry",
        message: navigator.onLine === false ? "You're offline. Try again when you reconnect." : "Something went wrong.",
      }))
      .then((outcome) => {
        if (cancelled) return;
        // Only a final answer forgets the invite; waking up or a dropped connection keeps it.
        if (outcome.kind === "final" || (outcome.kind === "preview" && outcome.preview.state === "member")) clearInvite();
        setLoaded({ token: stored, outcome });
      });
    return () => {
      cancelled = true;
    };
  }, [signedIn, stored, attempt]);

  if (token === null) {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">{forgotten !== null ? "Invite forgotten" : "This invite link isn't complete"}</h1>
        <p>
          {forgotten !== null
            ? "This browser no longer holds that invite."
            : "Open the whole link you were sent, or ask the person who sent it for a new one."}
        </p>
        {signedIn && <Link href="/splits" className="underline underline-offset-4">Go to your groups</Link>}
      </section>
    );
  }

  const forget = (
    <button
      type="button"
      className="self-start underline underline-offset-4"
      onClick={() => {
        clearInvite();
        setForgotten(token);
      }}
    >
      This invite isn&apos;t for me: forget it
    </button>
  );

  if (!signedIn) {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">You&apos;ve been invited to share costs</h1>
        <p>Sign in, or create an account, to see the group and join it. You&apos;ll come straight back here.</p>
        <Link href="/login?next=/join" className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
          Sign in or create an account
        </Link>
        {forget}
      </section>
    );
  }

  const outcome = loaded?.token === token ? loaded.outcome : null;
  if (outcome === null) return <p role="status">Loading your invite...</p>;
  if (outcome.kind === "final") {
    return (
      <section role="alert" className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">This invite can&apos;t be used</h1>
        <p>{outcome.message}</p>
        <Link href="/splits" className="self-start underline underline-offset-4">Go to your groups</Link>
      </section>
    );
  }
  if (outcome.kind === "signin") {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">Sign in again to see your invite</h1>
        <p>Your session ended. Your invite is kept in this browser.</p>
        <Link href="/login?next=/join" className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
          Sign in
        </Link>
      </section>
    );
  }
  if (outcome.kind === "retry") {
    return (
      <section role="alert" className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">We couldn&apos;t open your invite yet</h1>
        <p>{outcome.message} Your invite is kept in this browser.</p>
        <button
          type="button"
          onClick={() => setAttempt((n) => n + 1)}
          className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt"
        >
          Try again
        </button>
      </section>
    );
  }
  const p = outcome.preview;
  if (p.state === "member") {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">You&apos;re already in {p.group_name}</h1>
        {p.group_id && (
          <Link href={`/splits/${p.group_id}`} className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
            Open {p.group_name}
          </Link>
        )}
      </section>
    );
  }

  const onJoin = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const adult = new FormData(e.currentTarget).get("adult") === "on";
    start(async () => {
      const r = await runAction(() => claimInvite(token, adult));
      if (!r.ok) {
        setMessage(r.error);
        return;
      }
      clearInvite();
      router.replace(`/splits/${r.data.group_id}`);
    });
  };

  return (
    <form onSubmit={onJoin} className="flex flex-col gap-4" aria-labelledby="join-heading">
      <h1 id="join-heading" className="text-2xl font-bold">
        {p.inviter_name ?? "Someone"} invited you to {p.group_name}
      </h1>
      <p>
        {p.member_count} {p.member_count === 1 ? "person" : "people"} share costs here. You&apos;ll join as{" "}
        <strong>{p.seat_name}</strong>, and anything already added for {p.seat_name} stays with you.
      </p>
      <p className="text-sm">Members see this group&apos;s shared costs only, never your accounts, bills or income.</p>
      {p.needs_age_confirmation && (
        <label className="flex items-center gap-2">
          <input type="checkbox" name="adult" required className="size-5" />
          <span>I&apos;m 18 or older</span>
        </label>
      )}
      <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        {pending ? "Joining..." : `Join ${p.group_name} as ${p.seat_name}`}
      </button>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
      {forget}
    </form>
  );
}
