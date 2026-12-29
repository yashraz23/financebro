import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { api, deletePeople, freshPerson, signInAs } from "./people";

// SPEC §7.2 and §12 M4 "done when": two people on two phones share a real expense and agree on
// the balance. Two browser contexts are two phones (separate cookies and storage; each inherits
// the project's 390px viewport). Every test makes its own people and deletes them afterwards.
const SHOTS = path.join(__dirname, "..", "..", "..", "evals", "screenshots", "images");

test.afterAll(async ({ playwright }) => deletePeople(playwright));

async function shot(page: Page, name: string) {
  const dir = process.env.SCREENSHOT_DIR;
  if (dir) await page.screenshot({ path: path.join(dir, `${name}-${test.info().project.name}.png`), fullPage: true });
}

const myBalance = (page: Page) => page.getByTestId("my-balance");

/** Pick up one of the two phones: the page in front is the one a person is looking at (React
 * reveals streamed content on an animation frame, which a page in the back never gets). */
async function lookAt(page: Page) {
  await page.bringToFront();
  await expect(page.getByText("Loading the group...")).toHaveCount(0);
}

async function noSidewaysScroll(page: Page) {
  if (test.info().project.name !== "phone") return;
  expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
}

test("two people on two phones share an expense and agree on the balance", async ({ browser, request }) => {
  test.setTimeout(120_000);
  const ana = await freshPerson(request, "splits-ana");
  const bea = await freshPerson(request, "splits-bea", false); // brand new: hasn't said they're 18+
  const phoneA = await browser.newContext();
  const phoneB = await browser.newContext();
  try {
    const a = await phoneA.newPage();
    const b = await phoneB.newPage();
    const errors: string[] = [];
    for (const p of [a, b]) p.on("console", (m) => m.type() === "error" && errors.push(m.text()));

    // Ana starts a group, adds Bea by name and makes her an invite link.
    await a.bringToFront();
    await a.goto("/login");
    await signInAs(a, ana);
    await a.goto("/splits");
    await a.getByLabel("Group name").fill("Flat 4B");
    await a.getByLabel("Your name in the group").fill("Ana");
    await a.getByRole("button", { name: "Start the group" }).click();
    await expect(a.getByRole("heading", { name: "Flat 4B", level: 1 })).toBeVisible();
    await a.getByLabel("Add someone by name").fill("Bea");
    await a.getByRole("button", { name: "Add this person" }).click();
    await expect(a.getByTestId("members")).toContainText("Bea · not joined yet");
    await a.getByRole("button", { name: "Invite Bea" }).click();
    const link = await a.getByTestId("invite-link").inputValue();
    expect(link).toMatch(/\/join#[A-Za-z0-9_-]{43}$/);
    await shot(a, "m4-invite");
    // Ana opening her own link is told she's already in (the link still works for Bea).
    const own = await phoneA.newPage();
    await own.goto(link);
    await expect(own.getByRole("heading", { name: "You're already in Flat 4B" })).toBeVisible();
    await own.close();
    await a.bringToFront();

    // Bea opens the link signed out, signs in, says she's 18+, and joins as Bea.
    await b.bringToFront();
    await b.goto(link);
    await expect(b.getByRole("heading", { name: "You've been invited to share costs" })).toBeVisible();
    expect(b.url()).not.toContain("#"); // the token left the address bar
    await b.getByRole("link", { name: "Sign in or create an account" }).click();
    await expect(b.getByTestId("invite-banner")).toBeVisible();
    await signInAs(b, bea, /\/join$/);
    await expect(b.getByRole("heading", { name: "Ana invited you to Flat 4B" })).toBeVisible();
    await expect(b.getByText("You'll join as")).toContainText("Bea");
    await b.getByLabel("I'm 18 or older").check();
    await shot(b, "m4-join");
    await b.getByRole("button", { name: "Join Flat 4B as Bea" }).click();
    // exact: the join page's own heading ("Ana invited you to Flat 4B") must not count as joined.
    await expect(b.getByRole("heading", { name: "Flat 4B", level: 1, exact: true })).toBeVisible();

    // Ana adds a $60.00 dinner she paid, split equally. The page shows the API's shares.
    await a.reload();
    await lookAt(a);
    await expect(a.getByTestId("members")).toContainText("Bea · joined");
    await a.getByRole("button", { name: "Add an expense" }).click();
    await a.getByLabel("What was it").fill("Dinner");
    await a.getByLabel("Amount", { exact: true }).fill("60.00");
    await expect(a.getByTestId("share-preview")).toHaveText(["$30.00", "$30.00"]);
    await a.getByRole("button", { name: "Add $60.00, split 2 ways" }).click();
    await expect(myBalance(a)).toContainText("You're owed $30.00");
    await expect(myBalance(a)).toContainText("Bea owes you $30.00");

    // Bea's phone agrees.
    await b.reload();
    await lookAt(b);
    await expect(myBalance(b)).toBeVisible();
    await expect(myBalance(b)).toContainText("You owe $30.00");
    await expect(myBalance(b)).toContainText("You owe Ana $30.00");
    const everyone = async (p: Page) =>
      (await p.getByTestId("everyone-balance").allTextContents()).join(" | ").replace(/\s+/g, " ").trim();
    expect(await everyone(b)).toBe(await everyone(a));
    expect(await everyone(a)).toContain("gets back $30.00");
    await shot(b, "m4-group-bea");
    await lookAt(a);
    await shot(a, "m4-group-ana");
    await lookAt(b);

    // Bea pays Ana back elsewhere and records it; both see it settled.
    await b.getByRole("button", { name: "Settle up" }).click();
    await b.getByRole("button", { name: "Record $30.00 paid to Ana" }).click();
    await expect(myBalance(b)).toContainText("All settled up in USD");
    await a.reload();
    await lookAt(a);
    await expect(myBalance(a)).toContainText("All settled up in USD");

    // Ana says the money never came: it stops counting on both phones until she withdraws that.
    await a.getByRole("button", { name: "This $30.00 payment didn't happen" }).click();
    await expect(a.getByTestId("disputed")).toContainText("Disputed by Ana: not counted until you agree");
    await expect(myBalance(a)).toContainText("You're owed $30.00");
    await b.reload();
    await lookAt(b);
    await expect(b.getByTestId("disputed")).toBeVisible();
    await expect(b.getByTestId("disputed")).toContainText("Disputed by Ana");
    await expect(myBalance(b)).toContainText("You owe $30.00");
    expect(await everyone(b)).toBe(await everyone(a));
    await lookAt(a);
    await a.getByRole("button", { name: "Withdraw my dispute" }).click();
    await expect(myBalance(a)).toContainText("All settled up in USD");

    // Ana changes the dinner to $90.00; Bea sees the change in the history and owes $15.00 more.
    await a.getByRole("button", { name: "Change Dinner" }).click();
    await a.getByLabel("Amount", { exact: true }).fill("90.00");
    await expect(a.getByTestId("share-preview")).toHaveText(["$45.00", "$45.00"]);
    await a.getByRole("button", { name: "Save $90.00, split 2 ways" }).click();
    await expect(myBalance(a)).toContainText("Bea owes you $15.00");
    await b.reload();
    await lookAt(b);
    await expect(myBalance(b)).toContainText("You owe Ana $15.00");
    await b.getByText(/Show the latest \d+ changes/).click();
    await expect(b.getByTestId("history")).toContainText("Ana changed Dinner: total $60.00 → $90.00");
    await noSidewaysScroll(a);
    await noSidewaysScroll(b);
    expect(errors).toEqual([]);
  } finally {
    await phoneA.close();
    await phoneB.close();
  }
});

test("$100 split three ways gives the extra cent to the first person", async ({ page, request }) => {
  const me = await freshPerson(request, "splits-three");
  const group = await api<{ id: string }>(request, me, "POST", "/groups", { name: "Trip", kind: "trip", my_name: "Kai" });
  for (const name of ["Lee", "Mo"]) await api(request, me, "POST", `/groups/${group.id}/members`, { display_name: name });
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto(`/splits/${group.id}`);
  await page.getByRole("button", { name: "Add an expense" }).click();
  await page.getByLabel("What was it").fill("Cabin");
  await page.getByLabel("Amount", { exact: true }).fill("100");
  await expect(page.getByTestId("share-preview")).toHaveText(["$33.34", "$33.33", "$33.33"]);
  await page.getByRole("button", { name: "Add $100.00, split 3 ways" }).click();
  await expect(myBalance(page)).toContainText("You're owed $66.66");
  await page.getByText("Who owes what").click();
  await expect(page.getByTestId("expenses")).toContainText("You: $33.34");
  await shot(page, "m4-three-ways");
  // Deleting asks first, for everyone in the group.
  await page.getByRole("button", { name: "Delete Cabin" }).click();
  await expect(page.getByRole("group", { name: "Confirm deleting Cabin" })).toContainText("for everyone in the group");
  await page.getByRole("button", { name: "Keep it" }).click();
  await expect(page.getByTestId("expenses")).toContainText("Cabin");
  await page.getByRole("button", { name: "Delete Cabin" }).click();
  await page.getByRole("button", { name: "Delete Cabin for good" }).click();
  await expect(myBalance(page)).toContainText("Nothing added yet");
  await noSidewaysScroll(page);
});

test("a screenshot can be split into a group from the Inbox", async ({ page, request }) => {
  const me = await freshPerson(request, "splits-inbox");
  const group = await api<{ id: string }>(request, me, "POST", "/groups", { name: "Lunch club", my_name: "Ray" });
  await api(request, me, "POST", `/groups/${group.id}/members`, { display_name: "Sol" });
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto("/inbox");
  await expect(page.getByRole("heading", { name: "Add a screenshot" })).toBeVisible();
  await page.waitForLoadState("networkidle"); // the upload handler is attached once the page hydrates
  await page.getByLabel("Choose a screenshot").setInputFiles(path.join(SHOTS, "p01-detail.png"));
  const card = page.getByRole("form").filter({ hasText: "Corner Cafe" });
  await expect(card).toBeVisible({ timeout: 30_000 });
  await card.getByRole("button", { name: "Split", exact: true }).click();
  await card.getByLabel("Group").selectOption({ label: "Lunch club" });
  await shot(page, "m4-inbox-split");
  await card.getByRole("button", { name: "Add $23.40 and split it with Lunch club (2 ways)" }).click();
  await expect(page.getByRole("list", { name: "Just done" })).toContainText("split it with Lunch club", { timeout: 15_000 });
  const g = await api<{ balances: { nets: { net_minor: number }[] }[]; expenses: { total_minor: number }[] }>(
    request, me, "GET", `/groups/${group.id}`,
  );
  expect(g.expenses.map((e) => e.total_minor)).toEqual([2340]);
  expect(g.balances[0].nets.map((n) => n.net_minor)).toEqual([1170, -1170]);
});

test("with no groups, Split starts one from the Inbox card", async ({ page, request }) => {
  const me = await freshPerson(request, "splits-first");
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto("/inbox");
  await expect(page.getByRole("heading", { name: "Add a screenshot" })).toBeVisible();
  await page.waitForLoadState("networkidle"); // the upload handler is attached once the page hydrates
  await page.getByLabel("Choose a screenshot").setInputFiles(path.join(SHOTS, "p01-detail.png"));
  const card = page.getByRole("form").filter({ hasText: "Corner Cafe" });
  await expect(card).toBeVisible({ timeout: 30_000 });
  await card.getByRole("button", { name: "Split", exact: true }).click();
  await card.getByLabel("Your name in the group").fill("Ida");
  await card.getByLabel("Who else, separated by commas").fill("Jun");
  await card.getByRole("button", { name: "Start the group and split $23.40 2 ways" }).click();
  await expect(page.getByRole("list", { name: "Just done" })).toContainText("split it in Shared costs", { timeout: 15_000 });
  await page.goto("/splits");
  await expect(page.getByRole("link", { name: /Shared costs/ })).toContainText("You're owed $11.70");
});

test("coming back to the app refreshes the group without losing a half-filled form", async ({ page, request }) => {
  const me = await freshPerson(request, "splits-back");
  const group = await api<{ id: string }>(request, me, "POST", "/groups", { name: "Home", my_name: "Noa" });
  await api(request, me, "POST", `/groups/${group.id}/members`, { display_name: "Oli" });
  await page.goto("/login");
  await signInAs(page, me);
  await page.goto(`/splits/${group.id}`);
  await page.getByRole("button", { name: "Add an expense" }).click();
  await page.getByLabel("What was it").fill("Plants");
  // The phone comes back to the browser: the page fetches the latest, and the form stays.
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await page.waitForLoadState("networkidle");
  await expect(page.getByText("Loading the group...")).toHaveCount(0);
  await expect(page.getByLabel("What was it")).toHaveValue("Plants");
});
