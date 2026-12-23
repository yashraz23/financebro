"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { readInvite } from "@/lib/invite-stash";
import { nextFromLocation } from "@/lib/safe-next";
import { createClient } from "@/lib/supabase/client";

type Mode = "sign-in" | "sign-up";

export function LoginForm() {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("sign-in");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");
    setBusy(true);
    setError(null);
    setNotice(null);
    const supabase = createClient();
    try {
      if (mode === "sign-in") {
        const { error: signInError } = await supabase.auth.signInWithPassword({ email, password });
        if (signInError) {
          setError("That email and password don't match an account, or the email isn't confirmed yet.");
          return;
        }
        router.replace(nextFromLocation() ?? "/");
        router.refresh();
      } else {
        const { error: signUpError } = await supabase.auth.signUp({
          email,
          password,
          options: { emailRedirectTo: `${window.location.origin}/auth/confirm` },
        });
        if (signUpError) {
          setError(signUpError.message);
          return;
        }
        setNotice(
          "Check your email for a confirmation link. Running locally? Open the Mailpit inbox at http://127.0.0.1:54324." +
            (readInvite() ? " Open it in this browser and you'll come back to your invite." : ""),
        );
      }
    } catch {
      setError("We couldn't reach the sign-in service. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  }

  const signingIn = mode === "sign-in";
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" aria-describedby="form-status">
      <label className="flex flex-col gap-1">
        <span className="font-bold">Email</span>
        <input
          name="email"
          type="email"
          autoComplete="email"
          required
          className="rounded-md border border-current/40 bg-card px-3 py-2 text-base"
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Password</span>
        <input
          name="password"
          type="password"
          autoComplete={signingIn ? "current-password" : "new-password"}
          minLength={8}
          required
          className="rounded-md border border-current/40 bg-card px-3 py-2 text-base"
        />
        {!signingIn && <span className="text-sm">At least 8 characters, with letters and numbers.</span>}
      </label>
      <div id="form-status" role="status" aria-live="polite" className="min-h-6">
        {error && <p className="font-bold text-trouble">Couldn&apos;t continue: {error}</p>}
        {notice && <p>{notice}</p>}
      </div>
      <button
        type="submit"
        disabled={busy}
        className="rounded-md bg-sign-yellow px-4 py-3 text-base font-bold text-asphalt disabled:opacity-60"
      >
        {busy ? "Working..." : signingIn ? "Sign in" : "Create my account"}
      </button>
      <button
        type="button"
        onClick={() => {
          setMode(signingIn ? "sign-up" : "sign-in");
          setError(null);
          setNotice(null);
        }}
        className="underline underline-offset-4"
      >
        {signingIn ? "New here? Create an account" : "Already have an account? Sign in"}
      </button>
    </form>
  );
}

// Sign in with a 6-digit code (DECISIONS D-004): works inside an installed app, where an emailed
// link would open the browser instead. Existing accounts only; new people use "Create an account".
export function CodeLogin() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      const { error } = await createClient().auth.signInWithOtp({
        email: email.trim(),
        options: { shouldCreateUser: false },
      });
      if (error) {
        setMessage("We couldn't send a code to that email. Check it, or create an account.");
        return;
      }
      setSent(true);
      setMessage("We emailed you a 6-digit code. Running locally? It's in Mailpit at http://127.0.0.1:54324.");
    } catch {
      setMessage("We couldn't reach the sign-in service. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  }

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = String(new FormData(event.currentTarget).get("code") ?? "").replace(/\s/g, "");
    setBusy(true);
    setMessage(null);
    try {
      const { error } = await createClient().auth.verifyOtp({ email: email.trim(), token, type: "email" });
      if (error) {
        setMessage("That code didn't work. Check it, or ask for a new one.");
        return;
      }
      router.replace(nextFromLocation() ?? "/");
      router.refresh();
    } catch {
      setMessage("We couldn't reach the sign-in service. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="self-start underline underline-offset-4">
        Email me a sign-in code instead
      </button>
    );
  }
  return (
    <section aria-labelledby="code-login" className="flex flex-col gap-3 rounded-md bg-card p-4">
      <h2 id="code-login" className="font-bold">Sign in with a code</h2>
      {!sent ? (
        <form onSubmit={send} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1">
            <span>Email for the code</span>
            <input value={email} onChange={(e) => setEmail(e.target.value)} type="email" autoComplete="email" required className="rounded-md border border-current/40 bg-card px-3 py-2 text-base" />
          </label>
          <button type="submit" disabled={busy} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
            {busy ? "Sending..." : "Email me a code"}
          </button>
        </form>
      ) : (
        <form onSubmit={verify} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1">
            <span>6-digit code</span>
            <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,7}" required className="rounded-md border border-current/40 bg-card px-3 py-2 font-mono text-xl tracking-[0.3em]" />
          </label>
          <button type="submit" disabled={busy} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
            {busy ? "Checking..." : "Sign in with this code"}
          </button>
        </form>
      )}
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </section>
  );
}
