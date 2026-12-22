// PreToolUse hook (SPEC §14) for Edit/Write/MultiEdit/NotebookEdit. Blocks:
// 1. any env file (.env, .env.local, .env.production, ...) except .env.example (names only);
// 2. migrations that are already applied, meaning the file exists on origin/main (or main).
// Exit 2 blocks the tool call and shows stderr to Claude.
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = process.env.CLAUDE_PROJECT_DIR || path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

const raw = await new Promise((resolve) => {
  let data = "";
  process.stdin.on("data", (c) => (data += c));
  process.stdin.on("end", () => resolve(data));
  setTimeout(() => resolve(data), 2000);
});

let filePath = "";
try {
  // PowerShell pipes add a UTF-8 byte-order mark; drop it before parsing.
  const text = raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw;
  const input = JSON.parse(text);
  filePath = input?.tool_input?.file_path || input?.tool_input?.notebook_path || "";
} catch {
  process.exit(0);
}
if (!filePath) process.exit(0);

// On Windows the path arrives with backslashes; compare as repo-relative POSIX paths.
const rel = path.relative(ROOT, path.resolve(ROOT, filePath)).split(path.sep).join("/");
const base = path.posix.basename(rel);

if (/^\.env/.test(base) && base !== ".env.example") {
  process.stderr.write(
    `${rel} is an env file and may hold secrets. Claude never edits env files: local ones are ` +
      "written by `node scripts/env.mjs`; hosted values live in Vercel/Render. Only .env.example " +
      "(names, no values) is editable.\n",
  );
  process.exit(2);
}

if (!rel.startsWith("supabase/migrations/")) process.exit(0);

function listOn(ref) {
  const r = spawnSync("git", ["ls-tree", "-r", "--name-only", ref, "--", "supabase/migrations"], {
    cwd: ROOT,
    encoding: "utf8",
  });
  return r.status === 0 ? r.stdout.split("\n").filter(Boolean) : null;
}

const applied = listOn("origin/main") ?? listOn("main") ?? [];
if (applied.includes(rel)) {
  process.stderr.write(
    `${rel} is already on main, so it counts as applied. Never edit an applied migration: ` +
      "create a new one with `pnpm exec supabase migration new <name>` instead.\n",
  );
  process.exit(2);
}
process.exit(0);
