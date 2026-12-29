import { expect, test } from "@playwright/test";
import { deletePeople, freshPerson, signInAs } from "./people";

// SPEC §7.6 and §7.7: the Taxes page links every claim to the IRS with its tax year and shows the
// note; risk checks each give a reason; the scam check lists warning signs and never says "safe".
test.afterAll(async ({ playwright }) => deletePeople(playwright));

test("taxes are linked and risk checks explain themselves", async ({ page, request }) => {
  const me = await freshPerson(request, "tax-web");
  await page.goto("/login");
  await signInAs(page, me);

  await page.goto("/more/taxes");
  await expect(page.getByTestId("tax-note")).toHaveText("General information, not tax advice. Check with a tax professional for your situation.");
  const items = page.getByTestId("tax-items").getByRole("listitem");
  await expect(items.first()).toContainText("April 15, 2027");
  const links = page.getByTestId("tax-items").getByRole("link");
  const count = await links.count();
  expect(count).toBeGreaterThanOrEqual(10);
  for (let i = 0; i < count; i++) {
    expect(await links.nth(i).getAttribute("href")).toMatch(/^https:\/\/www\.irs\.gov\//);
  }

  await page.goto("/more/risk");
  await expect(page.getByTestId("risk-checks")).toContainText("Overdraft");
  await expect(page.getByTestId("risk-checks")).toContainText("rule of thumb");
  await page.getByLabel(/Paste a text, email or message/).fill("URGENT: this is the IRS. Pay with gift cards within 24 hours or a warrant will be issued.");
  await page.getByRole("button", { name: "Check for warning signs" }).click();
  const result = page.getByTestId("scam-result");
  await expect(result).toContainText("warning sign");
  await expect(result).toContainText("gift cards");
  await expect(result).not.toContainText("is safe");
});
