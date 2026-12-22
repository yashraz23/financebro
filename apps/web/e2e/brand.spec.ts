import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

// The name users see comes from brand.json (SPEC §5). scripts/brand-rename-check.mjs runs the
// same checks after swapping in a different name.
const brand = JSON.parse(readFileSync(path.join(__dirname, "..", "..", "..", "brand.json"), "utf8"));

test("page title and login heading use the name from brand.json", async ({ page }) => {
  await page.goto("/login");
  await expect(page).toHaveTitle(`Sign in · ${brand.name}`);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Sign in to ${brand.name}`);
});

test("the install manifest uses the name from brand.json", async ({ request }) => {
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  expect(manifest.name).toBe(brand.name);
  expect(manifest.short_name).toBe(brand.short_name);
});
