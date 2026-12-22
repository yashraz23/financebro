// One command starts everything on Windows, macOS or Linux: `pnpm dev` (SPEC §12 M0).
// 1. checks free disk space   2. makes sure Docker is running   3. writes login email templates
// 4. starts local Supabase    5. writes local env files   6. applies migrations, seeds demo data
// if missing   7. runs the web app (:3000) and the API (:8000) side by side.
import { spawnSync } from "node:child_process";
import { existsSync, statfsSync } from "node:fs";
import path from "node:path";
import concurrently from "concurrently";
import { ROOT, writeLocalEnvFiles } from "./env.mjs";

const MIN_FREE_GB = 5;

function step(msg) {
  console.log(`\n> ${msg}`);
}

function fail(msg) {
  console.error(`\n[dev] ${msg}`);
  process.exit(1);
}

// Fixed command strings only. shell:true is needed on Windows to run .cmd shims (pnpm, uv).
function run(cmd, { cwd = ROOT, quiet = false } = {}) {
  const r = spawnSync(cmd, { cwd, shell: true, stdio: quiet ? "ignore" : "inherit" });
  return r.status === 0;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

step("Checking free disk space");
const fs = statfsSync(ROOT);
const freeGb = (fs.bavail * fs.bsize) / 1024 ** 3;
if (freeGb < MIN_FREE_GB) {
  fail(`Only ${freeGb.toFixed(1)} GB free. Local Supabase needs at least ${MIN_FREE_GB} GB. Free some space and retry.`);
}
console.log(`${freeGb.toFixed(1)} GB free`);

step("Checking Docker");
if (!run("docker info", { quiet: true })) {
  console.log("Docker is not running. Starting Docker Desktop...");
  run("docker desktop start", { quiet: true });
  let up = false;
  for (let i = 0; i < 60 && !up; i++) {
    await sleep(3000);
    up = run("docker info", { quiet: true });
  }
  if (!up) fail("Docker did not start. Open Docker Desktop yourself, wait until it says running, then run `pnpm dev` again.");
}
console.log("Docker is running");

step("Writing login email templates from brand.json");
if (!run("node scripts/gen-email-templates.mjs")) fail("Generating email templates failed.");

step("Starting local Supabase (database, login, email inbox)");
if (!run("pnpm exec supabase start")) fail("`supabase start` failed. See the output above.");

step("Writing local env files (kept if they already exist)");
const written = writeLocalEnvFiles();
console.log(written.length ? `wrote ${written.join(", ")}` : "already present");

step("Applying pending migrations");
if (!run("pnpm exec supabase migration up")) fail("Applying migrations failed. See the output above.");

const apiDir = path.join(ROOT, "apps", "api");
if (existsSync(path.join(apiDir, "demo", "seed.py"))) {
  step("Seeding demo data if the database is empty");
  if (!run("uv run python -m demo.seed --if-empty", { cwd: apiDir })) fail("Seeding demo data failed. See the output above.");
}

step("Starting web (http://localhost:3000) and API (http://localhost:8000)");
const { result } = concurrently(
  [
    { command: "pnpm --filter web dev", name: "web", prefixColor: "yellow" },
    { command: "uv run uvicorn main:app --reload --port 8000", name: "api", cwd: apiDir, prefixColor: "cyan" },
  ],
  // Next restarts itself when next.config.ts changes; let it come back instead of stopping everything.
  { killOthersOn: ["failure"], prefix: "name", restartTries: 2, restartDelay: 1000 },
);
result.catch(() => process.exit(1));
