import { expect, test } from "@playwright/test";
import { signIn, signOut } from "./helpers";

// SPEC §12 M0: two users can't see each other's data, checked through the real browser flow.
test("signed-out visitors are sent to the login page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
});

test("Maya and Devon each see only their own accounts and bills", async ({ page }) => {
  await signIn(page, "maya@demo.test");
  await expect(page.getByRole("table", { name: /bills leaving/i })).toContainText("Rent (my share)");
  await expect(page.getByRole("table", { name: /bills leaving/i })).not.toContainText("Mortgage");
  await page.goto("/more");
  await expect(page.getByTestId("signed-in-email")).toHaveText("maya@demo.test");
  const mayas = page.getByTestId("accounts");
  await expect(mayas).toContainText("Everyday checking");
  await expect(mayas).not.toContainText("Joint checking");
  await expect(mayas.getByRole("listitem")).toHaveCount(2);
  await signOut(page);

  await signIn(page, "devon@demo.test");
  await expect(page.getByRole("table", { name: /bills leaving/i })).toContainText("Mortgage");
  await expect(page.getByRole("table", { name: /bills leaving/i })).not.toContainText("Rent (my share)");
  await page.goto("/more");
  const devons = page.getByTestId("accounts");
  await expect(devons).toContainText("Joint checking");
  await expect(devons).not.toContainText("Everyday checking");
  await expect(devons.getByRole("listitem")).toHaveCount(4);
});

test("a wrong password is refused with a clear message", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("maya@demo.test");
  await page.getByLabel("Password").fill("not-the-password-1");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("don't match");
});
