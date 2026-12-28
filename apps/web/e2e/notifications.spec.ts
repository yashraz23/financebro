import { expect, test } from "@playwright/test";
import { deletePeople, freshPerson, signInAs } from "./people";

// SPEC §7.3 notices in the app, and push on this device. The browser's real push service isn't
// reachable from a test browser, so subscribe() returns a stand-in on an allowed push host.
test.afterAll(async ({ playwright }) => deletePeople(playwright));

test("notices show on the Runway and the notifications page, and push can be turned on", async ({ page, request }) => {
  const me = await freshPerson(request, "nw-web");
  // Headless Chromium can't grant the notifications permission, so the prompt is stood in for too.
  await page.addInitScript(() => {
    Object.defineProperty(Notification, "permission", { get: () => "granted" });
    Notification.requestPermission = async () => "granted";
    const b64 = (n: number, first?: number) => {
      const bytes = new Uint8Array(n);
      crypto.getRandomValues(bytes);
      if (first !== undefined) bytes[0] = first;
      return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    };
    const fake = {
      endpoint: `https://fcm.googleapis.com/fcm/send/e2e-${Math.random().toString(36).slice(2)}`,
      toJSON() {
        return { endpoint: this.endpoint, keys: { p256dh: b64(65, 4), auth: b64(16) } };
      },
      options: { applicationServerKey: null, userVisibleOnly: true },
      unsubscribe: async () => true,
    };
    // @ts-expect-error test stand-in
    PushManager.prototype.subscribe = async () => fake;
    // @ts-expect-error test stand-in
    PushManager.prototype.getSubscription = async () => fake;
  });

  await page.goto("/login");
  await signInAs(page, me);
  await page.goto("/more/notifications");
  await expect(page.getByText("No notices yet. We check your bills and your Runway every morning at 8.")).toBeVisible();

  await page.getByRole("button", { name: "Turn on notifications on this device" }).click();
  await expect(page.getByTestId("notifications-message")).toHaveText("Notifications are on for this device.");
  await expect(page.getByText("1 device gets push notifications.")).toBeVisible();
  await expect(page.getByTestId("devices").getByRole("button", { name: /^Remove / })).toBeVisible();

  // One time alone isn't quiet hours: nothing is saved, and it says why.
  await page.getByLabel("From", { exact: true }).fill("22:00");
  await page.getByRole("button", { name: "Save quiet hours" }).click();
  await expect(page.getByTestId("notifications-message")).toHaveText("Give quiet hours both a start and an end, or clear both to turn them off.");
  await page.getByLabel("To", { exact: true }).fill("07:00");
  await page.getByRole("button", { name: "Save quiet hours" }).click();
  await expect(page.getByTestId("notifications-message")).toHaveText("No pushes from 22:00 to 07:00.");

  await page.getByRole("button", { name: "Send me a test notice" }).click();
  await expect(page.getByTestId("notices")).toContainText("Test notice");

  await page.goto("/");
  await expect(page.getByTestId("notices-strip")).toContainText("Test notice");
  await page.getByRole("link", { name: "See all notices" }).click();
  await page.getByRole("button", { name: "Mark all as read" }).click();
  await expect(page.getByTestId("notifications-message")).toHaveText("All marked as read.");
  await page.goto("/");
  await expect(page.getByTestId("notices-strip")).toHaveCount(0);

  await page.goto("/more/notifications");
  await page.getByRole("button", { name: "Stop all notifications" }).click();
  await expect(page.getByText("No devices get push notifications.")).toBeVisible();
});
