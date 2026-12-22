// Server actions are network calls from the browser: offline (or a dropped connection) makes them
// reject before the server code runs, so the server's own error handling never sees it. Every
// client call goes through this, so the user gets a designed message instead of a crash (SPEC §8).
export type ActionOutcome<T> = { ok: true; data: T } | { ok: false; error: string };

export async function runAction<T>(fn: () => Promise<ActionOutcome<T>>): Promise<ActionOutcome<T>> {
  try {
    return await fn();
  } catch {
    const offline = typeof navigator !== "undefined" && navigator.onLine === false;
    return {
      ok: false,
      error: offline
        ? "You're offline. This will work again when you reconnect."
        : "Something went wrong. Try again in a moment.",
    };
  }
}
