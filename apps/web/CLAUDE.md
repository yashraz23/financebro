@AGENTS.md

# apps/web

- Next.js 16: the session proxy is `proxy.ts` (never `middleware.ts`). Check the bundled docs in
  `node_modules/next/dist/docs/` before using any Next API.
- Cache Components is on. Code that reads the session sits inside `<Suspense>` and calls
  `await connection()` first (see `lib/supabase/server.ts`).
- The browser uses Supabase only to sign in and out. All data comes from the API (`lib/api.ts`)
  with the user's Bearer token; the API and row-level security decide what they can see.
- The app name comes from `lib/brand.ts` (repo-root `brand.json`). Never type it here.
- Status is never shown by color alone; buttons say what happens; design for 390px first (SPEC §8).
- Tests: `pnpm test` (Vitest), `pnpm e2e` (Playwright, phone 390px and desktop 1280px; needs the
  local stack with demo data). `SCREENSHOT_DIR=<dir> pnpm e2e` saves evidence screenshots.
