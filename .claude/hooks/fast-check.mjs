// Stop hook (SPEC §14): blocks Claude from finishing while the fast check fails.
// Fast check = web typecheck + lint, api ruff + format + mypy, money tests, brand-name scan.
// Exit 0 lets Claude stop; exit 2 sends stderr back to Claude as the reason to keep working.
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = process.env.CLAUDE_PROJECT_DIR || path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

let input = {};
try {
  const raw = await new Promise((resolve) => {
    let data = "";
    process.stdin.on("data", (c) => (data += c));
    process.stdin.on("end", () => resolve(data));
    setTimeout(() => resolve(data), 2000);
  });
  const text = (raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw).trim(); // PowerShell pipes add a BOM
  input = text ? JSON.parse(text) : {};
} catch {
  input = {};
}

// Already continuing because of this hook: never loop on a condition that can't resolve.
if (input.stop_hook_active) process.exit(0);

const status = spawnSync("git", ["status", "--porcelain"], { cwd: ROOT, encoding: "utf8" });
const changed = (status.stdout || "")
  .split("\n")
  .map((l) => l.slice(3).trim())
  .filter(Boolean);
// Nothing changed, or only docs changed: nothing for the fast check to catch.
if (changed.length === 0 || changed.every((f) => f.toLowerCase().endsWith(".md"))) process.exit(0);

const apiDir = path.join(ROOT, "apps", "api");
const checks = [
  ["web typecheck", "pnpm --filter web typecheck", ROOT],
  ["web lint", "pnpm --filter web lint", ROOT],
  ["api ruff", "uv run ruff check .", apiDir],
  ["api format", "uv run ruff format --check .", apiDir],
  ["api mypy", "uv run mypy .", apiDir],
  ["money tests", "uv run pytest tests/money --disable-socket -p no:cacheprovider", apiDir],
  ["brand name", "node scripts/check-brand.mjs", ROOT],
];

const failures = [];
for (const [name, cmd, cwd] of checks) {
  // Fixed command strings only; shell:true lets Windows run the pnpm/uv .cmd shims.
  const r = spawnSync(cmd, { cwd, shell: true, encoding: "utf8", maxBuffer: 16 * 1024 * 1024 });
  if (r.status !== 0) {
    const out = `${r.stdout || ""}${r.stderr || ""}`.trim().split("\n").slice(-25).join("\n");
    failures.push(`--- ${name} failed (${cmd}) ---\n${out}`);
  }
}

if (failures.length) {
  process.stderr.write(`Fast check failed. Fix these before finishing:\n\n${failures.join("\n\n")}\n`);
  process.exit(2);
}
process.exit(0);
