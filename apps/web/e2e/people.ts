import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, type APIRequestContext, type Page, type PlaywrightWorkerArgs } from "@playwright/test";
import { DEMO_PASSWORD } from "./helpers";

// Fresh users for e2e tests (each test gets its own, and they're deleted afterwards), so tests
// never share state and the demo people are never changed.
export const API = process.env.API_URL ?? "http://127.0.0.1:8000";

export function apiEnv(): Record<string, string> {
  const file = readFileSync(path.join(__dirname, "..", "..", "api", ".env"), "utf8");
  return Object.fromEntries(
    file
      .split(/\r?\n/)
      .filter((l) => l.includes("=") && !l.startsWith("#"))
      .map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]),
  );
}

export type Person = { id: string; email: string; token: string };
const created: string[] = [];

/** A confirmed account; with onboard, also 18+, USD, UTC and a $1,200 checking balance. */
export async function freshPerson(request: APIRequestContext, prefix: string, onboard = true): Promise<Person> {
  const env = apiEnv();
  const admin = { apikey: env.SUPABASE_SECRET_KEY, Authorization: `Bearer ${env.SUPABASE_SECRET_KEY}` };
  const email = `${prefix}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.test`;
  const made = await request.post(`${env.SUPABASE_URL}/auth/v1/admin/users`, {
    headers: admin,
    data: { email, password: DEMO_PASSWORD, email_confirm: true },
  });
  expect(made.ok()).toBeTruthy();
  const id = (await made.json()).id as string;
  created.push(id);
  const login = await request.post(`${env.SUPABASE_URL}/auth/v1/token?grant_type=password`, {
    headers: { apikey: env.SUPABASE_SECRET_KEY },
    data: { email, password: DEMO_PASSWORD },
  });
  const token = (await login.json()).access_token as string;
  if (onboard) {
    const res = await request.post(`${API}/onboarding`, {
      headers: { Authorization: `Bearer ${token}` },
      data: { age_confirmed: true, country: "US", home_currency: "USD", time_zone: "UTC", balance_minor: 120000 },
    });
    expect(res.ok()).toBeTruthy();
  }
  return { id, email, token };
}

export async function deletePeople(playwright: PlaywrightWorkerArgs["playwright"]) {
  const env = apiEnv();
  const ctx = await playwright.request.newContext();
  for (const id of created.splice(0)) {
    await ctx.delete(`${env.SUPABASE_URL}/auth/v1/admin/users/${id}`, {
      headers: { apikey: env.SUPABASE_SECRET_KEY, Authorization: `Bearer ${env.SUPABASE_SECRET_KEY}` },
    });
  }
  await ctx.dispose();
}

/** Sign in on the login page and wait to leave it. */
export async function signInAs(page: Page, p: Person, landing: RegExp = /\/$/) {
  await page.getByLabel("Email").fill(p.email);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(landing);
}

export async function api<T>(request: APIRequestContext, p: Person, method: "GET" | "POST", url: string, data?: unknown): Promise<T> {
  const res = await request.fetch(`${API}${url}`, { method, headers: { Authorization: `Bearer ${p.token}` }, data });
  expect(res.ok(), `${method} ${url} gave ${res.status()}`).toBeTruthy();
  return (await res.json()) as T;
}
