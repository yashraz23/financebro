// Proves a database backup can be restored (SPEC §12 M8): `pnpm backup:test`.
// Dumps the local database, restores it into a scratch database next to it, then compares every
// table's row count and checksum, the security policies, the functions and the triggers, and checks
// that row-level security still separates people. The scratch database is dropped at the end.
//   --file <dump>  restore a dump taken from the hosted project instead (docs/DEPLOY.md section 7).
//                  Nothing to compare with, so it checks the restore, the policies and the counts.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

const DB = "supabase_db_financebro"; // project_id in supabase/config.jsonc

const SCRATCH = "backup_restore_test";
const DUMP = "/tmp/backup-restore-test.dump";
const args = process.argv.slice(2);
const file = args.includes("--file") ? args[args.indexOf("--file") + 1] : null;
if (args.includes("--file") && (!file || !existsSync(file))) fail("--file needs the path of an existing dump");

function fail(message) {
  console.error(`\n[backup-test] FAILED: ${message}`);
  process.exit(1);
}

function docker(cmd, input) {
  const r = spawnSync("docker", cmd, { input, encoding: "utf8", maxBuffer: 1 << 28 });
  if (r.status !== 0) throw new Error((r.stderr || r.error?.message || "docker failed").trim().slice(0, 2000));
  return r.stdout.trim();
}
const sql = (db, query) =>
  docker(["exec", "-i", DB, "psql", "-X", "-q", "-U", "supabase_admin", "-d", db, "-At", "-v", "ON_ERROR_STOP=1"], query);

// One line per table: name, rows, checksum of every row in a fixed order.
const TABLES = `select quote_ident(schemaname) || '.' || quote_ident(tablename) from pg_tables
  where schemaname in ('public', 'auth') order by 1;`;
function contents(db) {
  const tables = sql(db, TABLES).split("\n").filter(Boolean);
  const query = tables
    .map((t) => `select '${t}', count(*), coalesce(md5(string_agg(md5(t::text), '' order by md5(t::text))), '-') from ${t} t;`)
    .join("\n");
  return sql(db, query).split("\n");
}
// (Brackets are dropped from constraints: Postgres prints redundant ones differently after a restore.)
const structure = (db) =>
  sql(
    db,
    `select 'policy', schemaname, tablename, policyname, cmd, roles::text, qual, with_check from pg_policies
       where schemaname in ('public', 'auth') order by 3, 4;
     select 'rls', relname, relrowsecurity, relforcerowsecurity from pg_class
       where relnamespace = 'public'::regnamespace and relkind = 'r' order by 2;
     select 'function', proname, md5(prosrc), prosecdef, proacl::text from pg_proc
       where pronamespace = 'public'::regnamespace order by 2, 3;
     select 'trigger', tgrelid::regclass::text, tgname, tgenabled from pg_trigger t join pg_class c on c.oid = t.tgrelid
       where not tgisinternal and c.relnamespace::regnamespace::text in ('public', 'auth') order by 2, 3;
     select 'constraint', conrelid::regclass::text, conname, translate(pg_get_constraintdef(oid), '()', '') from pg_constraint
       where connamespace = 'public'::regnamespace order by 2, 3;`,
  );

const started = Date.now();
let problem = null;
try {
  sql("postgres", `drop database if exists ${SCRATCH};`);
  if (file) {
    docker(["cp", path.resolve(file), `${DB}:${DUMP}`]);
  } else {
    // Custom format, only our schema and the logins: the rest belongs to Supabase and comes with
    // any new project.
    docker(["exec", DB, "pg_dump", "-U", "supabase_admin", "-d", "postgres", "-Fc", "-n", "public", "-n", "auth", "-f", DUMP]);
  }
  sql("postgres", `create database ${SCRATCH} template template0;`);
  // A new project already has these.
  sql(
    SCRATCH,
    `drop schema public; create schema extensions; grant usage on schema extensions to public;
     create extension "uuid-ossp" schema extensions; create extension pgcrypto schema extensions;
     create extension vector schema extensions;`,
  );
  docker(["exec", DB, "pg_restore", "-U", "supabase_admin", "-d", SCRATCH, "--exit-on-error", DUMP]);

  const restored = contents(SCRATCH);
  if (!file) {
    const source = contents("postgres");
    const changed = source.filter((line, i) => line !== restored[i]);
    if (changed.length || source.length !== restored.length) {
      throw new Error(`tables differ: ${changed.map((l) => l.split("|")[0]).join(", ") || "different tables"} (stop the app first?)`);
    }
    const [before, after] = [structure("postgres").split("\n"), structure(SCRATCH).split("\n")];
    const odd = [...before.filter((l) => !after.includes(l)), ...after.filter((l) => !before.includes(l))];
    if (odd.length) throw new Error(`the structure differs:\n${odd.slice(0, 6).join("\n")}`);
  }
  const rows = restored.reduce((n, line) => n + Number(line.split("|")[1]), 0);
  if (rows === 0) throw new Error("the restored database is empty");

  // A restored database must still keep people apart.
  const who = sql(SCRATCH, "select user_id from public.accounts group by 1 order by 1 limit 1;");
  if (who) {
    const mine = sql(SCRATCH, `select count(*) from public.accounts where user_id = '${who}';`);
    const seen = sql(
      SCRATCH,
      `begin; select set_config('request.jwt.claims', '{"sub":"${who}","role":"authenticated"}', true) is null;
       set local role authenticated; select count(*) from public.accounts; rollback;`,
    )
      .split("\n")
      .pop();
    if (mine !== seen) throw new Error(`row-level security is off: one person sees ${seen} accounts instead of ${mine}`);
  }
  console.log(`tables: ${restored.length}, rows: ${rows}${file ? "" : " (every table's rows and checksum match the source)"}`);
  console.log(`row-level security after the restore: ${who ? "one person sees only their own accounts" : "no accounts to check with"}`);
} catch (error) {
  problem = error.message;
} finally {
  try {
    sql("postgres", `drop database if exists ${SCRATCH};`);
    docker(["exec", DB, "rm", "-f", DUMP]);
  } catch (error) {
    problem ??= `cleaning up: ${error.message}`;
  }
}
if (problem) fail(problem);
console.log(`backup restored and checked in ${((Date.now() - started) / 1000).toFixed(1)}s`);
