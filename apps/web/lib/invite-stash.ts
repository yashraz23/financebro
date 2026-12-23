// An invite link (/join#token) opened while signed out is kept in this browser for 30 minutes, so
// signing in or creating an account can come back to it. Only this browser sees it; it is cleared
// when the invite is used, refused, or the user signs out. Browser only.
const KEY = "join-invite";
const MAX_AGE_MS = 30 * 60 * 1000;
export const TOKEN_RE = /^[A-Za-z0-9_-]{43}$/;

export function stashInvite(token: string): void {
  if (!TOKEN_RE.test(token)) return;
  try {
    localStorage.setItem(KEY, JSON.stringify({ token, at: Date.now() }));
  } catch {
    // Private browsing can refuse storage; the link can simply be opened again.
  }
}

export function readInvite(): string | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const { token, at } = JSON.parse(raw) as { token?: unknown; at?: unknown };
    if (typeof token !== "string" || !TOKEN_RE.test(token) || typeof at !== "number" || Date.now() - at > MAX_AGE_MS) {
      localStorage.removeItem(KEY);
      return null;
    }
    return token;
  } catch {
    return null;
  }
}

export function clearInvite(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // nothing to clear
  }
}
