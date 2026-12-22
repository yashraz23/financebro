import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

// SPEC §12 M2 "a new user gets a Runway in under 2 minutes": sign up, confirm the email from the
// local Mailpit inbox, answer the four onboarding steps, see the Runway. The whole flow is timed.
const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:54324";
const brand = JSON.parse(readFileSync(path.join(__dirname, "..", "..", "..", "brand.json"), "utf8"));

function inDays(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

test("a new user signs up and has a Runway in under 2 minutes", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "one sign-up per run is enough");
  const started = Date.now();
  const email = `signup-${Date.now()}@example.test`;

  await page.goto("/login");
  await page.getByRole("button", { name: "New here? Create an account" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("Signup-test-1");
  await page.getByRole("button", { name: "Create my account" }).click();
  await expect(page.getByRole("status")).toContainText("Check your email");

  let messageId: string | undefined;
  await expect
    .poll(async () => {
      const res = await request.get(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:${email}`)}`);
      messageId = (await res.json()).messages?.[0]?.ID;
      return messageId;
    })
    .toBeTruthy();
  const message = await (await request.get(`${MAILPIT}/api/v1/message/${messageId}`)).json();
  expect(message.HTML).toContain(brand.name);
  const link = /href="([^"]*\/auth\/confirm\?[^"]+)"/.exec(message.HTML)?.[1]?.replaceAll("&amp;", "&");
  expect(link).toContain("token_hash=");
  await page.goto(link!);

  // A brand-new user lands on onboarding (SPEC §7.0).
  await expect(page).toHaveURL(/\/welcome$/);
  await page.getByLabel("Country").selectOption("US");
  await page.getByLabel("Currency you think in").selectOption("USD");
  await page.getByLabel("I'm 18 or older").check();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByText("A regular paycheck").click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Money in your main account now (USD)").fill("1200");
  await page.getByLabel("Amount", { exact: true }).fill("1500");
  await page.getByLabel("Date", { exact: true }).fill(inDays(9));
  await page.getByLabel("Bill name").fill("Rent");
  await page.getByLabel("Bill amount").fill("900");
  await page.getByLabel("Due date").fill(inDays(4));
  await page.getByLabel(/Roughly what you spend a day/).fill("25");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Upcoming bills" }).click();

  await expect(page.getByText("ABOUT $1,200", { exact: true })).toBeVisible();
  await expect(page.getByRole("table", { name: /bills leaving/i })).toContainText("Rent");
  await expect(page.getByText(/Rough forecast/)).toBeVisible();
  const seconds = (Date.now() - started) / 1000;
  console.log(`sign-up to Runway took ${seconds.toFixed(1)}s`);
  expect(seconds).toBeLessThan(120);
});
