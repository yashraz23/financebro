import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { DEMO_PASSWORD } from "./helpers";

// SPEC §7.1 / §12 M3 in the browser. The local API has no OpenRouter key, so it uses the fake
// reader, which knows the evaluation screenshots (evals/screenshots) by their pixel size. Every
// test signs up its own user, so the demo people's Runways are never changed.
const SHOTS = path.join(__dirname, "..", "..", "..", "evals", "screenshots", "images");
const API = process.env.API_URL ?? "http://127.0.0.1:8000";

function apiEnv(): Record<string, string> {
  const file = readFileSync(path.join(__dirname, "..", "..", "api", ".env"), "utf8");
  return Object.fromEntries(
    file
      .split(/\r?\n/)
      .filter((l) => l.includes("=") && !l.startsWith("#"))
      .map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]),
  );
}

type Person = { email: string; token: string };
const created: string[] = [];

// Each test's user is deleted afterwards, so local runs don't pile up accounts.
test.afterAll(async ({ playwright }) => {
  const env = apiEnv();
  const ctx = await playwright.request.newContext();
  for (const id of created.splice(0)) {
    await ctx.delete(`${env.SUPABASE_URL}/auth/v1/admin/users/${id}`, {
      headers: { apikey: env.SUPABASE_SECRET_KEY, Authorization: `Bearer ${env.SUPABASE_SECRET_KEY}` },
    });
  }
  await ctx.dispose();
});

async function freshPerson(request: APIRequestContext): Promise<Person> {
  const env = apiEnv();
  const admin = { apikey: env.SUPABASE_SECRET_KEY, Authorization: `Bearer ${env.SUPABASE_SECRET_KEY}` };
  const email = `inbox-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.test`;
  const made = await request.post(`${env.SUPABASE_URL}/auth/v1/admin/users`, {
    headers: admin,
    data: { email, password: DEMO_PASSWORD, email_confirm: true },
  });
  expect(made.ok()).toBeTruthy();
  created.push((await made.json()).id as string);
  const login = await request.post(`${env.SUPABASE_URL}/auth/v1/token?grant_type=password`, {
    headers: { apikey: env.SUPABASE_SECRET_KEY },
    data: { email, password: DEMO_PASSWORD },
  });
  const token = (await login.json()).access_token as string;
  const onboard = await request.post(`${API}/onboarding`, {
    headers: { Authorization: `Bearer ${token}` },
    data: { age_confirmed: true, country: "US", home_currency: "USD", time_zone: "UTC", balance_minor: 120000 },
  });
  expect(onboard.ok()).toBeTruthy();
  return { email, token };
}

async function signInAs(page: Page, p: Person) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(p.email);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  await page.goto("/inbox");
  await expect(page.getByRole("heading", { name: "Add a screenshot" })).toBeVisible();
}

const notice = (page: Page) => page.getByRole("region", { name: "Add a screenshot" }).getByRole("alert");
const justDone = (page: Page) => page.getByRole("list", { name: "Just done" });

async function upload(page: Page, file: string) {
  await page.getByLabel("Choose a screenshot").setInputFiles(path.join(SHOTS, file));
  await expect(notice(page)).toContainText(/Done|already|couldn't|isn't/, { timeout: 30_000 });
}

async function transactions(request: APIRequestContext, p: Person) {
  const res = await request.get(`${API}/transactions`, { headers: { Authorization: `Bearer ${p.token}` } });
  return (await res.json()) as { kind: string; amount_minor: number; merchant: string | null }[];
}

test("a screenshot becomes confirmed transactions, and its image is deleted", async ({ page, request }) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  const me = await freshPerson(request);
  await signInAs(page, me);
  await upload(page, "m01-list.png");

  const shot = page.getByRole("article", { name: "Screenshot" });
  await expect(shot.getByText("4 found to check")).toBeVisible();
  await expect(shot.getByText(/Not added: 1 declined payment/)).toBeVisible();
  const image = shot.getByRole("img", { name: /Your screenshot/ });
  await expect(image).toBeVisible();
  const src = await image.getAttribute("src");

  // The button says exactly what happens (SPEC §8).
  await shot.getByRole("button", { name: "Add $23.40 to spending" }).click();
  await expect(justDone(page)).toContainText("Added $23.40 at Corner Cafe.", { timeout: 15_000 });
  await shot.getByRole("button", { name: "Add $5.00 refund" }).click();
  await expect(justDone(page)).toContainText("Added $5.00 at Blue Fern Books.", { timeout: 15_000 });
  expect((await page.request.get(src!)).status()).toBe(200); // still two to go

  await page.getByRole("button", { name: "Discard everything from this screenshot" }).click();
  await expect(page.getByRole("heading", { name: "Nothing waiting" })).toBeVisible({ timeout: 15_000 });
  expect((await page.request.get(src!)).status()).toBe(404); // the image is gone

  const added = await transactions(request, me);
  expect(added.map((t) => [t.kind, t.amount_minor, t.merchant]).sort()).toEqual([
    ["purchase", -2340, "Corner Cafe"],
    ["refund", 500, "Blue Fern Books"],
  ]);
  if (test.info().project.name === "phone") {
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(sideways).toBe(false);
  }
  expect(errors).toEqual([]);
});

test("declined payments and chat screenshots add nothing", async ({ page, request }) => {
  const me = await freshPerson(request);
  await signInAs(page, me);
  await upload(page, "d01-declined-detail.png");
  await upload(page, "n01-chat.png");
  const recent = page.getByRole("region", { name: "Recent screenshots" });
  await expect(recent.getByText(/Not added: 1 declined payment/)).toBeVisible();
  await expect(recent.getByText(/didn't look like a payment or bank screen/)).toBeVisible();
  expect(await transactions(request, me)).toEqual([]);
});

test("a euro receipt on a dollar account asks for the dollar amount", async ({ page, request }) => {
  const me = await freshPerson(request);
  await signInAs(page, me);
  await upload(page, "e01-euro-detail.png");
  const card = page.getByRole("form").filter({ hasText: "Café Lumière" });
  await expect(card.getByText(/The screenshot shows 23,40\s€ \(EUR\)\. Type what it cost in USD/)).toBeVisible();
  await card.getByLabel("Amount (USD)").fill("25.31");
  await card.getByRole("button", { name: "Add $25.31 to spending" }).click();
  await expect(justDone(page)).toContainText("Added $25.31 at Café Lumière.", { timeout: 15_000 });
  const [added] = await transactions(request, me);
  expect(added.amount_minor).toBe(-2531);
});

test("switching to an account in another currency empties the amount", async ({ page, request }) => {
  const me = await freshPerson(request);
  await request.post(`${API}/accounts`, {
    headers: { Authorization: `Bearer ${me.token}` },
    data: { name: "Euro card", type: "credit_card", currency: "EUR" },
  });
  await signInAs(page, me);
  await upload(page, "p01-detail.png");
  const card = page.getByRole("form").filter({ hasText: "Corner Cafe" });
  await expect(card.getByLabel("Amount (USD)")).toHaveValue("23.40");
  await card.getByLabel("Account").selectOption({ label: "Euro card (EUR)" });
  await expect(card.getByLabel("Amount (EUR)")).toHaveValue(""); // never $23.40 relabelled as €23.40
  await card.getByLabel("Amount (EUR)").fill("21.50");
  await card.getByRole("button", { name: "Add €21.50 to spending" }).click();
  await expect(justDone(page)).toContainText("Added €21.50 at Corner Cafe.", { timeout: 15_000 });
});

test("pasting a screenshot reads it", async ({ page, request }) => {
  const me = await freshPerson(request);
  await signInAs(page, me);
  const bytes = readFileSync(path.join(SHOTS, "p01-detail.png")).toString("base64");
  await page.evaluate(async (b64) => {
    const data = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const transfer = new DataTransfer();
    transfer.items.add(new File([data], "shot.png", { type: "image/png" }));
    window.dispatchEvent(new ClipboardEvent("paste", { clipboardData: transfer }));
  }, bytes);
  await expect(page.getByRole("button", { name: "Add $23.40 to spending" })).toBeVisible({ timeout: 30_000 });
});

test("files that can't be screenshots are refused before upload", async ({ page, request }) => {
  const me = await freshPerson(request);
  await signInAs(page, me);
  const input = page.getByLabel("Choose a screenshot");
  await input.setInputFiles({ name: "big.png", mimeType: "image/png", buffer: Buffer.alloc(10 * 1024 * 1024 + 1) });
  await expect(notice(page)).toContainText("over 10 MB");
  await input.setInputFiles({ name: "notes.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.7") });
  await expect(notice(page)).toContainText("isn't an image");
});

test("a screenshot too blurry to read is refused before anything is read", async ({ page, request }) => {
  const me = await freshPerson(request);
  await signInAs(page, me);
  await page.waitForLoadState("networkidle");
  // b02 is unreadable on purpose: the reader would make up amounts, so nothing is read (rule 8).
  await page.getByLabel("Choose a screenshot").setInputFiles(path.join(SHOTS, "b02-list-unreadable.png"));
  await expect(notice(page)).toContainText("too blurry to read", { timeout: 30_000 });
  const inbox = await (await request.get(`${API}/inbox`, { headers: { Authorization: `Bearer ${me.token}` } })).json();
  expect(inbox.uploads).toEqual([]);
  expect(inbox.allowance.used).toBe(0); // a refusal costs none of the month's reads
});

test("Android's share sheet hands the screenshot to the inbox and keeps nothing", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "service workers behave the same on both sizes");
  const me = await freshPerson(request);
  await signInAs(page, me);
  // Wait until the worker controls this page. Its takeover (clients.claim) can miss a page that
  // was still loading; a page loaded after the worker is active is always controlled, so reload
  // once if needed (as a real phone's next visit would be).
  await page.evaluate(() => navigator.serviceWorker.ready);
  if (!(await page.evaluate(() => navigator.serviceWorker.controller !== null))) await page.reload();
  await expect.poll(() => page.evaluate(() => navigator.serviceWorker.controller !== null), { timeout: 10_000 }).toBe(true);
  const bytes = readFileSync(path.join(SHOTS, "r01-refund-detail.png")).toString("base64");
  // What the share sheet does: POST the file to the manifest's share_target action.
  const landed = await page.evaluate(async (b64) => {
    const form = new FormData();
    form.append("image", new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], "shared.png", { type: "image/png" }));
    const res = await fetch("/share-target", { method: "POST", body: form });
    return res.url;
  }, bytes);
  expect(landed).toContain("/inbox?share=1");
  await page.goto("/inbox?share=1");
  // Nothing is read until the user taps: any website could post an image to the share target.
  await expect(page.getByRole("img", { name: "The screenshot you shared" })).toBeVisible();
  expect(await page.evaluate(() => caches.has("share-target"))).toBe(false); // taken off the device
  expect((await (await request.get(`${API}/inbox`, { headers: { Authorization: `Bearer ${me.token}` } })).json()).uploads).toEqual([]);
  await page.getByRole("button", { name: "Read this screenshot" }).click();
  await expect(page.getByRole("button", { name: "Add $12.00 refund" })).toBeVisible({ timeout: 30_000 });
});

test("a share that missed the service worker explains itself", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "one is enough");
  const me = await freshPerson(request);
  await signInAs(page, me);
  const res = await request.post("/share-target", { multipart: { image: { name: "x.png", mimeType: "image/png", buffer: Buffer.from("x") } }, maxRedirects: 0 });
  expect(res.status()).toBe(303);
  expect(res.headers().location).toContain("/inbox?share=retry");
  await page.goto("/inbox?share=retry");
  await expect(notice(page)).toContainText("didn't reach the app");
});

test("a screenshot of a subscription payment marks the bill paid once", async ({ page, request }) => {
  const me = await freshPerson(request);
  // The eval screenshot m01 shows Lark Streaming -$16.99 on 2026-12-20; the bill is due two days later.
  const bill = await request.post(`${API}/bills`, {
    headers: { Authorization: `Bearer ${me.token}` },
    data: { name: "Lark Streaming", amount_minor: 1699, due_on: "2026-12-22", repeat: "monthly", type: "subscription" },
  });
  expect(bill.ok()).toBeTruthy();
  await signInAs(page, me);
  await upload(page, "m01-list.png");
  const card = page.getByRole("form").filter({ hasText: "Lark Streaming" });
  await expect(card.getByRole("checkbox", { name: /This pays your Lark Streaming bill due 2026-12-22/ })).toBeChecked();
  await card.getByRole("button", { name: "Add $16.99 and mark Lark Streaming paid" }).click();
  await expect(justDone(page)).toContainText("Added $16.99 at Lark Streaming.", { timeout: 15_000 });
  const bills = (await (await request.get(`${API}/bills`, { headers: { Authorization: `Bearer ${me.token}` } })).json()) as {
    name: string;
    next_due_on: string;
  }[];
  expect(bills.find((b) => b.name === "Lark Streaming")?.next_due_on).toBe("2027-01-22");
  const added = await transactions(request, me);
  expect(added.map((t) => t.amount_minor)).toEqual([-1699]); // the payment, once
});

test("capture the inbox for review", async ({ page, request }, info) => {
  const dir = process.env.SCREENSHOT_DIR;
  test.skip(!dir, "set SCREENSHOT_DIR to save evidence screenshots");
  const me = await freshPerson(request);
  await request.post(`${API}/bills`, {
    headers: { Authorization: `Bearer ${me.token}` },
    data: { name: "Lark Streaming", amount_minor: 1699, due_on: "2026-12-22", repeat: "monthly", type: "subscription" },
  });
  await signInAs(page, me);
  await upload(page, "m01-list.png");
  await upload(page, "e01-euro-detail.png");
  await upload(page, "d01-declined-detail.png");
  await page.screenshot({ path: path.join(dir!, `inbox-${info.project.name}.png`), fullPage: true });
});
