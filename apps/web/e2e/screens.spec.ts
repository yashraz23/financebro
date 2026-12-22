import { test } from "@playwright/test";
import path from "node:path";
import { signIn } from "./helpers";

// Evidence screenshots at 390px and 1280px (SPEC §14 step 4). Only runs when SCREENSHOT_DIR is set,
// so CI and normal runs don't write files.
const dir = process.env.SCREENSHOT_DIR;

test.skip(!dir, "set SCREENSHOT_DIR to capture screenshots");

test("capture login and home", async ({ page }, info) => {
  const out = (name: string) => path.join(dir!, `${info.project.name}-${name}.png`);
  await page.goto("/login");
  await page.screenshot({ path: out("login"), fullPage: true });
  await signIn(page, "maya@demo.test");
  await page.screenshot({ path: out("home-maya"), fullPage: true });
});
