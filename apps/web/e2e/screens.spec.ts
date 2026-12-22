import { test } from "@playwright/test";
import path from "node:path";
import { signIn } from "./helpers";

// Evidence screenshots at 390px and 1280px (SPEC §14 step 4). Only runs when SCREENSHOT_DIR is set,
// so CI and normal runs don't write files.
const dir = process.env.SCREENSHOT_DIR;

test.skip(!dir, "set SCREENSHOT_DIR to capture screenshots");

for (const persona of ["maya", "devon", "rosa", "walt"]) {
  test(`capture ${persona}'s Runway`, async ({ page }, info) => {
    await signIn(page, `${persona}@demo.test`);
    await page.screenshot({ path: path.join(dir!, `${info.project.name}-runway-${persona}.png`), fullPage: true });
  });
}

test("capture login, what-if, bills and add", async ({ page }, info) => {
  const out = (name: string) => path.join(dir!, `${info.project.name}-${name}.png`);
  await page.goto("/login");
  await page.screenshot({ path: out("login"), fullPage: true });
  await signIn(page, "maya@demo.test");
  await page.getByLabel("Bend the line: try a purchase").fill("$400 flight in 12 days");
  await page.getByRole("button", { name: "Bend the line" }).click();
  await page.getByRole("button", { name: "Back to my plan" }).waitFor();
  await page.waitForTimeout(800);
  await page.screenshot({ path: out("what-if"), fullPage: true });
  await page.goto("/bills");
  await page.screenshot({ path: out("bills"), fullPage: true });
  await page.goto("/add");
  await page.screenshot({ path: out("add"), fullPage: true });
});
