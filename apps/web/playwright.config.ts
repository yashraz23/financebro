import { defineConfig } from "@playwright/test";

// Needs the local Supabase stack with demo data (`pnpm dev` once, or CI's integration job).
// Locally, reuses running servers; in CI, starts the API and the built web app.
const ci = Boolean(process.env.CI);

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: ci ? 1 : 0,
  reporter: ci ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [
    // SPEC §8: design for a 390px-wide phone first, and check 1280px desktop.
    { name: "phone", use: { browserName: "chromium", viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
    { name: "desktop", use: { browserName: "chromium", viewport: { width: 1280, height: 800 } } },
  ],
  webServer: [
    {
      command: "uv run uvicorn main:app --port 8000",
      cwd: "../api",
      // The fake reader knows the evaluation screenshots; tests never spend on a real model, even
      // with an OpenRouter key in apps/api/.env. (A server you started yourself is reused as is:
      // start it with READER_MODE=fake PUSH_MODE=fake.)
      env: { READER_MODE: "fake", PUSH_MODE: "fake" },
      url: "http://127.0.0.1:8000/health",
      reuseExistingServer: !ci,
      timeout: 120_000,
    },
    {
      command: ci ? "pnpm start" : "pnpm dev",
      url: "http://localhost:3000/login",
      reuseExistingServer: !ci,
      timeout: 180_000,
    },
  ],
});
