// Public values only (they reach the browser). Secrets never live in apps/web.
function required(name: string, value: string | undefined): string {
  if (!value) throw new Error(`${name} is not set. Run \`pnpm dev\` (or node scripts/env.mjs) at the repo root.`);
  return value;
}

export const supabaseUrl = () => required("NEXT_PUBLIC_SUPABASE_URL", process.env.NEXT_PUBLIC_SUPABASE_URL);
export const supabasePublishableKey = () =>
  required("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY);

// Server-side address of the API (the browser never needs it in M0).
export const apiUrl = () => process.env.API_URL ?? "http://127.0.0.1:8000";
