// SPEC §12 M0 "done when": changing the name in brand.json changes it across the app.
// Temporarily writes a different brand.json, rebuilds, and checks every place users see the name:
// web page title, login heading and install manifest; API title and prompts; login email.
// Always restores the original brand.json. Usage: node scripts/brand-rename-check.mjs
import { spawn, spawnSync } from "node:child_process";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BRAND_FILE = path.join(ROOT, "brand.json");
const TEST_BRAND = {
  name: "Pocket Pilot",
  short_name: "Pilot",
  tagline: "Fly your money with confidence.",
  support_email: "",
};
const PORT = 3100;
const DIST_DIR = ".next-brand-check"; // keeps the test brand out of the real .next build
const buildEnv = { ...process.env, NEXT_DIST_DIR: DIST_DIR };

const original = readFileSync(BRAND_FILE, "utf8");
// next build with a custom distDir rewrites tsconfig.json to include that folder; put it back too.
const TSCONFIG = path.join(ROOT, "apps", "web", "tsconfig.json");
const originalTsconfig = readFileSync(TSCONFIG, "utf8");
const results = [];

// Put brand.json back even if the run is interrupted (Ctrl+C, a crash, process.exit).
const restore = () => {
  if (readFileSync(BRAND_FILE, "utf8") !== original) writeFileSync(BRAND_FILE, original);
  if (readFileSync(TSCONFIG, "utf8") !== originalTsconfig) writeFileSync(TSCONFIG, originalTsconfig);
};
process.on("exit", restore);
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => {
    restore();
    process.exit(130);
  });
}

function check(label, ok, detail = "") {
  results.push({ label, ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${label}${ok ? "" : `  ${detail}`}`);
}

function run(cmd, cwd = ROOT, env = process.env) {
  const r = spawnSync(cmd, { cwd, shell: true, encoding: "utf8", maxBuffer: 32 * 1024 * 1024, env });
  return { ok: r.status === 0, out: `${r.stdout ?? ""}${r.stderr ?? ""}` };
}

function killTree(child) {
  if (!child?.pid) return;
  if (process.platform === "win32") spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"]);
  else {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      child.kill("SIGTERM");
    }
  }
}

async function waitFor(url, timeoutMs) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    try {
      const res = await fetch(url);
      if (res.ok) return true;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
}

let server;
try {
  writeFileSync(BRAND_FILE, `${JSON.stringify(TEST_BRAND, null, 2)}\n`);
  const name = TEST_BRAND.name;

  // Login email
  check("email template regenerates", run("node scripts/gen-email-templates.mjs").ok);
  const email = readFileSync(path.join(ROOT, "supabase", "templates", "confirmation.html"), "utf8");
  check("login email names the new brand", email.includes(name));

  // API: OpenAPI title and prompts
  const py = run(
    `uv run python -c "import json; from main import app; from core.prompts import load_prompt; print(json.dumps({'title': app.title, 'prompt': load_prompt('coach')}))"`,
    path.join(ROOT, "apps", "api"),
  );
  let api = {};
  try {
    api = JSON.parse(py.out.trim().split("\n").pop());
  } catch {
    /* reported below */
  }
  check("API title uses the new brand", api.title === `${name} API`, py.out.slice(-300));
  check("Coach prompt uses the new brand", String(api.prompt ?? "").includes(name));

  // Web: production build with the new brand.json
  const build = run("pnpm --filter web build", ROOT, buildEnv);
  check("web app builds with the new brand", build.ok, build.out.slice(-600));
  if (build.ok) {
    server = spawn(`pnpm --filter web exec next start --port ${PORT}`, {
      cwd: ROOT,
      shell: true,
      env: buildEnv,
      stdio: "ignore",
      detached: process.platform !== "win32",
    });
    const up = await waitFor(`http://localhost:${PORT}/login`, 90_000);
    check("built web app starts", up);
    if (up) {
      const html = await (await fetch(`http://localhost:${PORT}/login`)).text();
      const title = /<title>([^<]*)<\/title>/.exec(html)?.[1] ?? "";
      check("page title uses the new brand", title.includes(name), `title was "${title}"`);
      check("login heading uses the new brand", html.includes(`Sign in to <!-- -->${name}`) || html.includes(`Sign in to ${name}`));
      const manifest = await (await fetch(`http://localhost:${PORT}/manifest.webmanifest`)).json();
      check("install name uses the new brand", manifest.name === name && manifest.short_name === TEST_BRAND.short_name);
    }
  }

  check("no hard-coded copy of the new name", run(`node scripts/check-brand.mjs --name "${name}"`).ok);
} finally {
  killTree(server);
  restore();
  // The test build holds the test name; delete it so lint/typecheck never see it.
  rmSync(path.join(ROOT, "apps", "web", DIST_DIR), { recursive: true, force: true });
  run("node scripts/gen-email-templates.mjs");
}

const failed = results.filter((r) => !r.ok);
console.log(`\nbrand rename check: ${results.length - failed.length}/${results.length} passed; brand.json restored`);
process.exit(failed.length ? 1 : 0);
