import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { api, deletePeople, freshPerson, signInAs } from "./people";

// SPEC §12 M8: a stranger tries any of the four demo people with no signup; export; delete
// everything; the waitlist; privacy and terms pages.
test.afterAll(async ({ playwright }) => deletePeople(playwright));

async function pick(page: Page, name: string) {
  await page.getByRole("button", { name: `Look around as ${name}` }).click();
  await expect(page).toHaveURL(/\/$/, { timeout: 20_000 });
  await expect(page.getByRole("heading", { name: "DEPARTURES" })).toBeVisible();
}

/** Leave nothing behind: a demo visitor can delete themselves like anyone else. */
async function eraseSelf(page: Page) {
  await page.goto("/more/data");
  await page.getByLabel(/to confirm/).fill("delete everything");
  await page.getByRole("button", { name: "Delete my account and data" }).click();
  await expect(page).toHaveURL(/\/login$/);
}

test("a stranger tries all four demo people without signing up", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("link", { name: "Try the demo" }).click();
  await expect(page).toHaveURL(/\/demo$/);
  for (const name of ["Maya", "Devon", "Rosa", "Walt"]) {
    await pick(page, name);
    const banner = page.getByTestId("demo-banner");
    await expect(banner).toContainText("made-up person");
    if (name === "Walt") await expect(page.getByText(/€/).first()).toBeVisible();
    // No sideways scroll with the banner in place.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await banner.getByRole("link", { name: "Try someone else" }).click();
    await expect(page.getByText("You have a demo open.")).toBeVisible();
  }
  await page.getByRole("link", { name: "Go back to it" }).click();
  await expect(page.getByTestId("demo-banner")).toBeVisible();
  await eraseSelf(page);
});

test("the demo leads to a real sign-up form", async ({ page }) => {
  await page.goto("/demo");
  await pick(page, "Maya");
  await page.getByTestId("demo-banner").getByRole("link", { name: "Create a free account" }).click();
  await expect(page).toHaveURL(/\/login\?new=1$/);
  await expect(page.getByRole("button", { name: "Create my account" })).toBeVisible();
  await expect(page.getByText(/you agree to the/)).toBeVisible();
});

test("a demo visitor with an invite link is sent to sign in, and keeps the invite", async ({ page }) => {
  await page.goto("/demo");
  await pick(page, "Rosa");
  await page.goto(`/join#${"a".repeat(43)}`);
  await expect(page.getByRole("heading", { name: "You've been invited to share costs" })).toBeVisible();
  await page.getByRole("link", { name: "Sign in or create an account" }).click();
  await expect(page).toHaveURL(/\/login\?next=\/join$/);
  await expect(page.getByLabel("Password")).toBeVisible();
});

test("someone signed in to a real account isn't offered the demo", async ({ page, request }) => {
  const person = await freshPerson(request, "launch-real");
  await page.goto("/login");
  await signInAs(page, person);
  await expect(page.getByTestId("demo-banner")).toHaveCount(0);
  await page.goto("/demo");
  await expect(page.getByText("You're signed in to your own account.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Look around as/ })).toHaveCount(0);
});

test("export my data, then delete everything", async ({ page, request }) => {
  const person = await freshPerson(request, "launch-data");
  await api(request, person, "GET", "/me");
  await page.goto("/login");
  await signInAs(page, person);
  await page.goto("/more");
  await page.getByRole("link", { name: "Export or delete my data" }).click();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download my data" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/-data-\d{4}-\d\d-\d\d\.json$/);
  const text = readFileSync((await download.path())!, "utf8");
  expect(text).toContain(person.email);
  expect(text).toContain("120000");
  JSON.parse(text);

  const button = page.getByRole("button", { name: "Delete my account and data" });
  await expect(button).toBeDisabled();
  await page.getByLabel(/to confirm/).fill("delete");
  await expect(button).toBeDisabled();
  await page.getByLabel(/to confirm/).fill("delete everything");
  await button.click();
  await expect(page).toHaveURL(/\/login$/);
  // The login itself is gone.
  await page.getByLabel("Email").fill(person.email);
  await page.getByLabel("Password").fill("demo-pass-1");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("status").first()).toContainText("don't match an account");
});

test("when signups are paused, people can join the waitlist", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the waitlist allows five tries an hour");
  await page.route("**/signup-status", (route) => route.fulfill({ json: { open: false }, headers: { "access-control-allow-origin": "*" } }));
  await page.goto("/login?new=1");
  await expect(page.getByText("New accounts are paused right now, unless we invited you.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Create my account" })).toBeEnabled(); // for invited people
  await page.getByRole("button", { name: "Join the waitlist" }).click();
  await expect(page.getByRole("heading", { name: "New accounts are paused" })).toBeVisible();
  await page.getByLabel("Email for the waitlist").fill(`wait-${Date.now()}@example.test`);
  await page.getByRole("button", { name: "Tell me when there's room" }).click();
  await expect(page.getByText("You're on the list.")).toBeVisible();
});

test("privacy and terms are public and name every outside service", async ({ page }) => {
  await page.goto("/privacy");
  for (const name of ["Supabase", "Render", "Vercel", "OpenRouter", "Google", "Resend", "Mozilla", "Cloudflare"]) {
    await expect(page.locator("dt", { hasText: name }).first()).toBeVisible();
  }
  await page.getByRole("link", { name: "Terms" }).click();
  await expect(page.getByRole("heading", { name: "Terms" })).toBeVisible();
});
