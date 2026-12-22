// Fails if the app name from brand.json is typed anywhere it must not be (SPEC §5):
// apps/** source, and database migrations/tests (table names, storage keys, routes).
// Usage: node scripts/check-brand.mjs [--name "Other Name"]
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SCAN_DIRS = ["apps", path.join("supabase", "migrations"), path.join("supabase", "tests")];
const SKIP_DIRS = new Set([
  "node_modules", ".next", ".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache",
  ".hypothesis", "playwright-report", "test-results", "coverage", "out", ".turbo",
]);
const SKIP_FILES = new Set(["pnpm-lock.yaml", "uv.lock", "next-env.d.ts"]);
const EXTENSIONS = new Set([
  ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".sql", ".yaml", ".yml", ".md", ".css",
  ".html", ".json", ".toml", ".txt",
]);

function names() {
  const i = process.argv.indexOf("--name");
  if (i !== -1 && process.argv[i + 1]) return [process.argv[i + 1]];
  const brand = JSON.parse(readFileSync(path.join(ROOT, "brand.json"), "utf8"));
  return [...new Set([brand.name, brand.short_name].filter((n) => n && n.length >= 3))];
}

function* walk(dir) {
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      // .next, .next-brand-check and any other Next build output is generated, not source.
      if (!SKIP_DIRS.has(entry) && !entry.startsWith(".next")) yield* walk(full);
    } else if (!SKIP_FILES.has(entry) && EXTENSIONS.has(path.extname(entry).toLowerCase())) {
      yield full;
    }
  }
}

const targets = names();
// Also catch the name without spaces or with dashes/underscores (e.g. "Finance Bro" -> financebro).
const patterns = targets.map((n) => {
  const letters = n.replace(/[^a-z0-9]/gi, "").split("").join("[\\s_-]?");
  return new RegExp(letters, "i");
});

const hits = [];
for (const dir of SCAN_DIRS) {
  for (const file of walk(path.join(ROOT, dir))) {
    const lines = readFileSync(file, "utf8").split(/\r?\n/);
    lines.forEach((line, i) => {
      if (patterns.some((p) => p.test(line))) {
        hits.push(`${path.relative(ROOT, file).split(path.sep).join("/")}:${i + 1}: ${line.trim().slice(0, 120)}`);
      }
    });
  }
}

if (hits.length) {
  console.error(`The app name (${targets.join(", ")}) is typed directly in ${hits.length} place(s). Read it from brand.json instead:`);
  for (const h of hits) console.error(`  ${h}`);
  process.exit(1);
}
console.log(`brand check: no hard-coded app name in ${SCAN_DIRS.join(", ")}`);
