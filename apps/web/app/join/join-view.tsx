"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore, useTransition, type FormEvent } from "react";
import { claimInvite, previewInvite } from "@/app/(app)/splits/actions";
import type { InvitePreview } from "@/lib/api";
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

type Loaded = { kind: "preview"; preview: InvitePreview } | { kind: "error"; message: string };

export function JoinView({ signedIn }: { signedIn: boolean }) {
  const router = useRouter();
  const token = useSyncExternalStore(subscribe, currentToken, () => null);
  const [loaded, setLoaded] = useState<{ token: string; value: Loaded } | null>(null);
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);

  // Keep the invite for after sign-in, and take the token out of the address bar and history.
  useEffect(() => {
    const fromHash = window.location.hash.slice(1);
    if (TOKEN_RE.test(fromHash)) {
      stashInvite(fromHash);
      window.history.replaceState(null, "", "/join");
      window.dispatchEvent(new Event(EVENT));
    }
  }, []);

  useEffect(() => {
    if (!signedIn || token === null) return;
    let cancelled = false;
    void runAction(() => previewInvite(token)).then((r) => {
      if (cancelled) return;
      if (!r.ok || r.data.state === "member") clearInvite();
      setLoaded({ token, value: r.ok ? { kind: "preview", preview: r.data } : { kind: "error", message: r.error } });
    });
    return () => {
      cancelled = true;
    };
  }, [signedIn, token]);

  if (token === null) {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">This invite link isn&apos;t complete</h1>
        <p>Open the whole link you were sent, or ask the person who sent it for a new one.</p>
        {signedIn && <Link href="/splits" className="underline underline-offset-4">Go to your groups</Link>}
      </section>
    );
  }

  if (!signedIn) {
    return (
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">You&apos;ve been invited to share costs</h1>
        <p>Sign in, or create an account, to see the group and join it. You&apos;ll come straight back here.</p>
        <Link href="/login?next=/join" className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
          Sign in or create an account
        </Link>
      </section>
    );
  }

  const value = loaded?.token === token ? loaded.value : null;
  if (value === null) return <p role="status">Loading your invite...</p>;
  if (value.kind === "error") {
    return (
      <section role="alert" className="flex flex-col gap-3">
        <h1 className="text-2xl font-bold">This invite can&apos;t be used</h1>
        <p>{value.message}</p>
        <Link href="/splits" className="self-start underline underline-offset-4">Go to your groups</Link>
      </section>
    );
  }
  const p = value.preview;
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
      <p className="text-sm">
        Members see this group&apos;s shared costs only, never your accounts, bills or income.
      </p>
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
    </form>
  );
}
