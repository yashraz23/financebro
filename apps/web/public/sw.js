// Service worker: only for Android's share sheet (SPEC §7.1 "the Android share menu once the app
// is installed"). It caches no pages and no data.
//
// A shared screenshot arrives as a POST to /share-target. The worker keeps it in Cache Storage on
// this device for at most 10 minutes and opens /inbox?share=1, where the user sees it and taps
// "Read this screenshot". Any website can post to this URL, so that tap is the real safeguard;
// a post that carries another site's referrer is also refused (a site can hide its referrer, so
// this alone isn't enough). Signing out deletes the stash, and so does any page load once it is
// older than 10 minutes.
const CACHE = "share-target";
const KEY = "/shared-image";
const MAX_BYTES = 10 * 1024 * 1024;
const MAX_AGE_MS = 10 * 60 * 1000;

async function dropStale() {
  if (!(await caches.has(CACHE))) return;
  const cache = await caches.open(CACHE);
  const stashed = await cache.match(KEY);
  const at = Number(stashed?.headers.get("X-Stashed-At") ?? "0");
  if (!stashed || Date.now() - at > MAX_AGE_MS) await caches.delete(CACHE);
}

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(Promise.all([self.clients.claim(), dropStale()])));

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (event.request.mode === "navigate") event.waitUntil(dropStale());
  if (event.request.method !== "POST") return;

  if (url.pathname === "/auth/signout") {
    // Never leave a shared image, or this device's notifications, behind for the next person.
    event.waitUntil(
      Promise.all([
        caches.delete(CACHE),
        self.registration.pushManager.getSubscription().then((s) => s && s.unsubscribe()).catch(() => undefined),
      ]),
    );
    return; // the sign-out itself goes to the server as usual
  }
  if (url.pathname !== "/share-target") return;

  event.respondWith(
    (async () => {
      try {
        // The share sheet sends no referrer; a form on another website does.
        const referrer = event.request.referrer;
        if (referrer && new URL(referrer).origin !== self.location.origin) {
          return Response.redirect("/inbox?share=retry", 303);
        }
        const data = await event.request.formData();
        const file = data.get("image");
        await caches.delete(CACHE);
        if (file && typeof file !== "string" && file.size > 0 && file.size <= MAX_BYTES) {
          const cache = await caches.open(CACHE);
          await cache.put(
            KEY,
            new Response(file, {
              headers: { "Content-Type": file.type || "application/octet-stream", "X-Stashed-At": String(Date.now()) },
            }),
          );
          return Response.redirect("/inbox?share=1", 303);
        }
      } catch {
        // fall through to the explanation
      }
      return Response.redirect("/inbox?share=retry", 303);
    })(),
  );
});

// Night Watch notices (SPEC §7.3). Always show something, so the browser keeps the subscription.
// A tap opens the notices page, never a link from the message.
self.addEventListener("push", (event) => {
  let title = "New notice";
  let body = "Open to see it.";
  let tag = "night-watch";
  try {
    const data = event.data ? event.data.json() : {};
    if (typeof data.title === "string") title = data.title.slice(0, 80);
    if (typeof data.body === "string") body = data.body.slice(0, 300);
    if (typeof data.tag === "string") tag = data.tag.slice(0, 40);
  } catch {
    // keep the plain text
  }
  event.waitUntil(self.registration.showNotification(title, { body, tag, icon: "/icons/icon-192.png" }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL("/more/notifications", self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
      const open = wins.find((w) => w.url.startsWith(self.location.origin));
      if (open) return open.navigate(target).then((w) => (w || open).focus());
      return self.clients.openWindow(target);
    }),
  );
});
