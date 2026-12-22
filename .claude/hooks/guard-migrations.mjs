// PreToolUse hook (SPEC §14): blocks edits to migrations that are already applied.
// "Applied" means the file exists on origin/main (falls back to main if there is no remote).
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
  // Strip a UTF-8 byte-order mark (PowerShell pipes add one) before parsing.
  const input = JSON.parse(raw.replace(/^﻿/, ""));
  filePath = input?.tool_input?.file_path || input?.tool_input?.notebook_path || "";
} catch {
  process.exit(0);
}
if (!filePath) process.exit(0);

// On Windows the path arrives with backslashes; compare as repo-relative POSIX paths.
const rel = path.relative(ROOT, path.resolve(ROOT, filePath)).split(path.sep).join("/");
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
