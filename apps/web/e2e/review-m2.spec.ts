import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

// Regressions from the end-of-M2 review (DECISIONS D-016).
const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:54324";

test("an existing user can sign in with an emailed 6-digit code", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "one code sign-in per run");
  const since = new Date().toISOString();
  await page.goto("/login");
  await page.getByRole("button", { name: "Email me a sign-in code instead" }).click();
  await page.getByLabel("Email for the code").fill("rosa@demo.test");
  await page.getByRole("button", { name: "Email me a code" }).click();
  await expect(page.getByRole("status").filter({ hasText: "6-digit code" })).toBeVisible();
  let code: string | undefined;
  await expect
    .poll(async () => {
      const res = await request.get(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:rosa@demo.test after:${since.slice(0, 10)}`)}`);
      const id = (await res.json()).messages?.[0]?.ID;
      if (!id) return undefined;
      const message = await (await request.get(`${MAILPIT}/api/v1/message/${id}`)).json();
      code = /data-code="(\d{6})"/.exec(message.HTML)?.[1];
      return code;
    })
    .toMatch(/^\d{6}$/);
  await page.getByLabel("6-digit code").fill(code!);
  await page.getByRole("button", { name: "Sign in with this code" }).click();
  await expect(page.getByRole("heading", { name: "DEPARTURES" })).toBeVisible();
});

test("going offline gives a designed message, not a crash", async ({ page, context }) => {
  await signIn(page, "maya@demo.test");
  await context.setOffline(true);
  await page.getByLabel("Bend the line: try a purchase").fill("$400 flight in 12 days");
  await page.getByRole("button", { name: "Bend the line" }).click();
  await expect(page.locator("#what-if-status")).toContainText(/offline|went wrong/i);
  await expect(page.getByRole("heading", { name: "DEPARTURES" })).toBeVisible();
  await context.setOffline(false);
});

test("keyboard focus is visible on the add-entry choices", async ({ page }) => {
  await signIn(page, "maya@demo.test");
  await page.goto("/add");
  await page.getByRole("radio", { name: "Refund" }).focus();
  await page.keyboard.press("ArrowRight");
  const outline = await page
    .locator("label", { has: page.locator("input:focus") })
    .evaluate((el) => getComputedStyle(el).outlineStyle);
  expect(outline).not.toBe("none");
});

test("Walt's chart labels zero in euros", async ({ page }) => {
  await signIn(page, "walt@demo.test");
  await expect(page.locator("svg text").filter({ hasText: "€0" })).toHaveCount(1);
  await expect(page.locator("svg text").filter({ hasText: "$0" })).toHaveCount(0);
});
