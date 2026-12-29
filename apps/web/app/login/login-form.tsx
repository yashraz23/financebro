"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore, type FormEvent } from "react";
import { CAPTCHA_FIRST, useCaptcha } from "@/components/captcha";
import { readInvite } from "@/lib/invite-stash";
import { joinWaitlist, signupsOpen } from "@/lib/public-api";
import { nextFromLocation } from "@/lib/safe-next";
import { createClient } from "@/lib/supabase/client";

type Mode = "sign-in" | "sign-up";
const LOCAL = process.env.NODE_ENV !== "production";
const nothing = () => () => undefined;
const wantsNew = () => new URLSearchParams(window.location.search).get("new") === "1";

export function LoginForm() {
  const router = useRouter();
  // "Create a free account" links open this form on sign-up (/login?new=1).
  const asked = useSyncExternalStore(nothing, wantsNew, () => false);
  const [chosen, setMode] = useState<Mode | null>(null);
  const mode: Mode = chosen ?? (asked ? "sign-up" : "sign-in");
  const [closed, setClosed] = useState(false); // new accounts are paused, except for invited people
  const [paused, setPaused] = useState(false); // showing the waitlist
  useEffect(() => {
    if (mode !== "sign-up") return;
    let gone = false;
    void signupsOpen().then((open) => {
      if (!gone) setClosed(!open);
    });
    return () => {
      gone = true;
    };
  }, [mode]);
  const captcha = useCaptcha();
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
      const captchaToken = captcha.take();
      if (captchaToken === null) return setError(CAPTCHA_FIRST);
      if (mode === "sign-in") {
        const { error: signInError } = await supabase.auth.signInWithPassword({ email, password, options: { captchaToken } });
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
          options: { emailRedirectTo: `${window.location.origin}/auth/confirm`, captchaToken },
        });
        if (signUpError?.status === 403) return setPaused(true); // the database's own check
        if (signUpError) {
          setError(signUpError.message);
          return;
        }
        setNotice(
          "Check your email for a confirmation link." +
            (LOCAL ? " Running locally? Open the Mailpit inbox at http://127.0.0.1:54324." : "") +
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
  if (paused) return <Waitlist back={() => { setPaused(false); setMode("sign-in"); }} />;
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
      {captcha.widget}
      {!signingIn && closed && (
        <p>
          New accounts are paused right now, unless we invited you.{" "}
          <button type="button" onClick={() => setPaused(true)} className="underline underline-offset-4">Join the waitlist</button>
        </p>
      )}
      {!signingIn && (
        <p className="text-sm">
          You need to be 18 or older. By creating an account you agree to the{" "}
          <Link href="/terms" className="underline underline-offset-4">terms</Link> and{" "}
          <Link href="/privacy" className="underline underline-offset-4">privacy page</Link>.
        </p>
      )}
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

// SPEC §4: near the monthly AI budget, new signups pause and people can ask to be told.
function Waitlist({ back }: { back: () => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = String(new FormData(event.currentTarget).get("email") ?? "").trim();
    setBusy(true);
    const result = await joinWaitlist(email);
    setMessage(result.ok ? "You're on the list. We'll email you when there's room." : result.error);
    setBusy(false);
  }
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4 rounded-md bg-card p-4">
      <h2 className="text-xl font-bold">New accounts are paused</h2>
      <p>
        We&apos;ve hit this month&apos;s limit. Leave your email and we&apos;ll tell you when there&apos;s room. We use it for
        nothing else. You can still <Link href="/demo" className="underline underline-offset-4">try the demo</Link>.
      </p>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Email for the waitlist</span>
        <input name="email" type="email" autoComplete="email" required className="rounded-md border border-current/40 bg-background px-3 py-2 text-base" />
      </label>
      <button type="submit" disabled={busy} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        {busy ? "Adding you..." : "Tell me when there's room"}
      </button>
      <p role="status" aria-live="polite" className="min-h-6">{message}</p>
      <button type="button" onClick={back} className="underline underline-offset-4">Already have an account? Sign in</button>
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
  const captcha = useCaptcha();

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const captchaToken = captcha.take();
    if (captchaToken === null) return setMessage(CAPTCHA_FIRST);
    setBusy(true);
    setMessage(null);
    try {
      const { error } = await createClient().auth.signInWithOtp({
        email: email.trim(),
        options: { shouldCreateUser: false, captchaToken },
      });
      if (error) {
        setMessage("We couldn't send a code to that email. Check it, or create an account.");
        return;
      }
      setSent(true);
      setMessage("We emailed you a 6-digit code." + (LOCAL ? " Running locally? It's in Mailpit at http://127.0.0.1:54324." : ""));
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
          {captcha.widget}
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
