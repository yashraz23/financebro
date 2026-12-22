import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

// SPEC §12 M2: the demo Runways make sense, and "$400 flight" bends the line.
test("Maya's Runway reads like the SPEC §8 board", async ({ page }) => {
  await signIn(page, "maya@demo.test");
  await expect(page.getByText("ABOUT $1,140", { exact: true })).toBeVisible();
  const board = page.getByRole("table", { name: /bills leaving/i });
  const row = (name: string) => board.getByRole("row").filter({ hasText: name }).first();
  await expect(row("Tunebox Music")).toContainText("+2");
  await expect(row("Tunebox Music")).toContainText("clear");
  await expect(row("Rent (my share)")).toContainText("+9");
  await expect(row("Rent (my share)")).toContainText("tight");
  await expect(row("Phone")).toContainText("clear");
  const arrivals = page.getByRole("table", { name: /money expected/i });
  await expect(arrivals).toContainText("+11");
  await expect(arrivals).toContainText("$620.00");
  // The headline names the first day below the buffer, not the low point (D-016).
  await expect(page.getByText(/Tight from .*below your \$100 buffer/)).toBeVisible();
});

test("a $400 flight bends the line and the plan comes back", async ({ page }) => {
  await signIn(page, "maya@demo.test");
  await page.getByLabel("Bend the line: try a purchase").fill("$400 flight in 12 days");
  await page.getByRole("button", { name: "Bend the line" }).click();
  await expect(page.getByRole("status").filter({ hasText: "$400.00 flight" })).toContainText(/becomes|still/);
  await expect(page.getByText(/Trouble|trouble/).first()).toBeVisible();
  await page.getByRole("button", { name: "Back to my plan" }).click();
  await expect(page.getByRole("button", { name: "Back to my plan" })).toHaveCount(0);
});

test("the Runway can be scrubbed with the keyboard", async ({ page }) => {
  await signIn(page, "maya@demo.test");
  const slider = page.getByRole("slider");
  await slider.focus();
  await page.keyboard.press("End");
  await expect(slider).toHaveAttribute("aria-valuenow", "35");
  await page.keyboard.press("ArrowLeft");
  await expect(slider).toHaveAttribute("aria-valuenow", "34");
  await expect(slider).toHaveAttribute("aria-valuetext", /Day \+34/);
});

test("Walt's Runway is in euros and clear", async ({ page }) => {
  await signIn(page, "walt@demo.test");
  await expect(page.getByText("ABOUT €2,130", { exact: true })).toBeVisible();
  await expect(page.getByText("You're clear for the next 35 days.")).toBeVisible();
});

for (const persona of ["maya", "devon", "rosa", "walt"]) {
  test(`${persona}'s pages never scroll sideways on a phone`, async ({ page }, info) => {
    test.skip(info.project.name !== "phone", "the 390px layout is what can overflow");
    await signIn(page, `${persona}@demo.test`);
    for (const path of ["/", "/bills", "/add", "/more"]) {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${path} is ${overflow}px wider than the screen`).toBeLessThanOrEqual(0);
    }
  });
}

test("the Runway logs no console errors, even with a what-if", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));
  await signIn(page, "devon@demo.test");
  await page.getByLabel("Bend the line: try a purchase").fill("$400 flight in 12 days");
  await page.getByRole("button", { name: "Bend the line" }).click();
  await page.getByRole("button", { name: "Back to my plan" }).click();
  await page.setViewportSize({ width: 700, height: 900 });
  await page.waitForTimeout(300);
  expect(errors).toEqual([]);
});
