import { expect, test } from "@playwright/test";
import { deletePeople, freshPerson, signInAs } from "./people";

// SPEC §12 M6: the Coach streams an answer with cards that load their own numbers, and the
// person can see and change what it remembers. The API runs with READER_MODE=fake, so the fake
// Coach answers (no model): same loop, Skeptic and cards as the real one.
test.afterAll(async ({ playwright }) => deletePeople(playwright));

test("the Coach answers with a card, and memory can be changed", async ({ page, request }) => {
  const me = await freshPerson(request, "coach-web");
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto("/coach");

  const started = Date.now();
  await page.getByRole("button", { name: "How am I doing this month?" }).click();
  const messages = page.getByTestId("coach-messages");
  await expect(messages).toContainText("Your money looks");
  expect(Date.now() - started).toBeLessThan(5_000); // first words within 5 s (SPEC §12 M6)
  await expect(page.getByTestId("coach-card").first()).toContainText("Your Runway");
  await expect(page.getByTestId("coach-card").first()).toContainText("Status:");

  await page.getByLabel("Your question").fill("Remember I like short answers");
  await page.getByRole("button", { name: "Ask the Coach" }).click();
  await expect(messages).toContainText("I'll remember that");

  await page.goto("/more/memory");
  await expect(page.getByTestId("memories").getByRole("textbox")).toHaveValue("I like short answers");
  await page.getByRole("button", { name: /^Delete / }).click();
  await expect(page.getByTestId("memory-message")).toHaveText("Deleted.");

  await page.goto("/coach");
  await expect(page.getByTestId("coach-messages")).toContainText("Your money looks"); // history kept
  await page.getByRole("button", { name: "Clear this chat" }).click();
  await expect(page.getByRole("button", { name: "How am I doing this month?" })).toBeVisible();
});
