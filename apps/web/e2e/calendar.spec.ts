import path from "node:path";
import { expect, test } from "@playwright/test";
import { deletePeople, freshPerson, signInAs } from "./people";

// SPEC §7.3 calendar, version 1: an exported .ics becomes suggested bills; nothing is added until
// the person says so. The sample calendar is invented (apps/api/tests/calendar/sample.ics).
test.afterAll(async ({ playwright }) => deletePeople(playwright));

const SAMPLE = path.join(__dirname, "..", "..", "api", "tests", "calendar", "sample.ics");

test("a calendar file becomes suggested bills, added only when confirmed", async ({ page, request }) => {
  const me = await freshPerson(request, "cal-web");
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto("/bills");
  await expect(page.getByRole("heading", { name: "Find bills in your calendar" })).toBeVisible();

  await page.getByTestId("ics-input").setInputFiles(SAMPLE);
  await expect(page.getByTestId("calendar-message")).toContainText("possible bill");
  const suggested = page.getByTestId("suggested-bills");
  await expect(suggested).toContainText("Pay rent $900, $900.00, every month");
  await expect(suggested).not.toContainText("birthday");
  await expect(suggested).not.toContainText("Overdue tax"); // a stranger's invitation

  await page.getByRole("button", { name: "Add Pay rent $900 as a bill" }).click();
  await expect(page.getByTestId("suggestions-message")).toHaveText("Added Pay rent $900 to your bills.");
  await expect(page.getByRole("button", { name: "Mark 2027-01-01 paid" })).toBeVisible();

  await page.getByRole("listitem").filter({ hasText: "Phone bill" }).getByRole("button", { name: "Not a bill" }).click();
  await expect(page.getByTestId("suggestions-message")).toContainText("won't be suggested again");
  await expect(suggested).not.toContainText("Phone bill");

  // The same file again suggests nothing new.
  await page.getByTestId("ics-input").setInputFiles(SAMPLE);
  await expect(page.getByTestId("calendar-message")).toHaveText("Nothing new in that calendar.");
});
