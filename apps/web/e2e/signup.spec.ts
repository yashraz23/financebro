import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

// New account -> confirmation email (generated from brand.json) -> link -> signed in.
// Reads the email from the local Mailpit inbox, so it only runs against the local stack.
const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:54324";
const brand = JSON.parse(readFileSync(path.join(__dirname, "..", "..", "..", "brand.json"), "utf8"));

test("a new user confirms their email and lands signed in", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "one sign-up per run is enough");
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
  await expect(page.getByTestId("signed-in-email")).toHaveText(email);
  await expect(page.getByText("No accounts yet.")).toBeVisible();
});
