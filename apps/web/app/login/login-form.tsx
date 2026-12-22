"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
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
        router.replace("/");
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
          "Check your email for a confirmation link. Running locally? Open the Mailpit inbox at http://127.0.0.1:54324.",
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
