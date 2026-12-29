// Runs after `pnpm install`: turns on the git hooks and writes the login email templates.
// Hosts such as Vercel may build from a copy without a .git folder, where `git config` fails.
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
if (existsSync(path.join(root, ".git"))) {
  execFileSync("git", ["config", "core.hooksPath", ".githooks"], { cwd: root, stdio: "inherit" });
}
await import("./gen-email-templates.mjs");
