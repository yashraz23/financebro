import type { Metadata } from "next";
import { InviteBanner } from "@/components/invite-banner";
import { brand } from "@/lib/brand";
import { CodeLogin, LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

const DEMO_LOGINS = ["maya@demo.test", "devon@demo.test", "rosa@demo.test", "walt@demo.test"];

export default function LoginPage() {
  const showDemo = process.env.NODE_ENV !== "production";
  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center gap-6 px-4 py-10">
      <header className="flex flex-col gap-2">
        <h1 className="text-3xl font-bold">Sign in to {brand.name}</h1>
        <p>{brand.tagline}</p>
      </header>
      <InviteBanner />
      <LoginForm />
      <CodeLogin />
      {showDemo && (
        <aside className="rounded-md border border-current/20 bg-card p-4 text-sm" aria-label="Local demo logins">
          <p className="font-bold">Local demo logins</p>
          <p>
            Password <code className="font-mono">demo-pass-1</code> for{" "}
            {DEMO_LOGINS.map((email, i) => (
              <span key={email}>
                <code className="font-mono">{email}</code>
                {i < DEMO_LOGINS.length - 1 ? ", " : ""}
              </span>
            ))}
            .
          </p>
        </aside>
      )}
    </main>
  );
}
