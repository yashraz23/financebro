// The two API calls that work without a login (signup status, waitlist). From the browser, so the
// API's limits count each visitor's own address.
const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

/** Whether new accounts are open. If the API can't say, true: the database still refuses. */
export async function signupsOpen(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/signup-status`, { cache: "no-store", signal: AbortSignal.timeout(8000) });
    return res.ok ? ((await res.json()) as { open: boolean }).open : true;
  } catch {
    return true;
  }
}

export async function joinWaitlist(email: string): Promise<{ ok: true } | { ok: false; error: string }> {
  try {
    const res = await fetch(`${BASE}/waitlist`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    if (res.ok) return { ok: true };
    if (res.status === 422) return { ok: false, error: "That doesn't look like an email address." };
    if (res.status === 429) return { ok: false, error: "Too many tries. Wait an hour and try again." };
  } catch {
    /* below */
  }
  return { ok: false, error: "We couldn't reach the server. It may be waking up; try again in a minute." };
}
