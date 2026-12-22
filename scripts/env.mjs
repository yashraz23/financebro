// Writes apps/web/.env.local and apps/api/.env from the running local Supabase stack.
// Usage: node scripts/env.mjs [--force]   (dev.mjs calls it; existing files are kept unless --force)
// Local values only. Hosted values are set in Vercel/Render, never written here.
import { execSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

// Local-only password for the api_user role, set by supabase/seed.sql (never used when hosted).
const API_USER_LOCAL_PASSWORD = "api_user_local_only";

export function supabaseStatus() {
  const out = execSync("pnpm exec supabase status -o json", {
    cwd: ROOT,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    shell: true,
  });
  const start = out.indexOf("{");
  return JSON.parse(out.slice(start, out.lastIndexOf("}") + 1));
}

export function envValues(status) {
  const dbHost = new URL(status.DB_URL);
  const db = `${dbHost.hostname}:${dbHost.port}${dbHost.pathname}`;
  return {
    web: {
      NEXT_PUBLIC_SUPABASE_URL: status.API_URL,
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: status.PUBLISHABLE_KEY,
      API_URL: "http://127.0.0.1:8000",
      NEXT_PUBLIC_API_URL: "http://localhost:8000",
    },
    api: {
      ENV: "local",
      SUPABASE_URL: status.API_URL,
      SUPABASE_SECRET_KEY: status.SECRET_KEY,
      DATABASE_URL: `postgresql+psycopg://api_user:${API_USER_LOCAL_PASSWORD}@${db}`,
      ADMIN_DATABASE_URL: `postgresql+psycopg://${dbHost.username}:${dbHost.password}@${db}`,
      WEB_ORIGIN: "http://localhost:3000",
    },
  };
}

function writeEnv(file, values, force) {
  if (existsSync(file) && !force) return false;
  const body = Object.entries(values)
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");
  writeFileSync(file, `# Written by scripts/env.mjs from the local Supabase stack. Local only.\n${body}\n`);
  return true;
}

export function writeLocalEnvFiles({ force = false } = {}) {
  const values = envValues(supabaseStatus());
  const written = [];
  if (writeEnv(path.join(ROOT, "apps", "web", ".env.local"), values.web, force)) written.push("apps/web/.env.local");
  if (writeEnv(path.join(ROOT, "apps", "api", ".env"), values.api, force)) written.push("apps/api/.env");
  return written;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const written = writeLocalEnvFiles({ force: process.argv.includes("--force") });
  console.log(written.length ? `wrote ${written.join(", ")}` : "env files already exist (use --force to rewrite)");
}
