// Service worker: only for Android's share sheet (SPEC §7.1 "the Android share menu once the app
// is installed"). It caches no pages and no data.
//
// A shared screenshot arrives as a POST to /share-target. The worker keeps it in Cache Storage
// on this device for at most 10 minutes and opens /inbox?share=1, where the page reads it once,
// deletes it, and prepares and uploads it like any other screenshot. Signing out deletes it too.
const CACHE = "share-target";
const KEY = "/shared-image";
const MAX_BYTES = 10 * 1024 * 1024;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || event.request.method !== "POST") return;

  if (url.pathname === "/auth/signout") {
    event.waitUntil(caches.delete(CACHE)); // never leave a shared image behind for the next person
    return; // the sign-out itself goes to the server as usual
  }
  if (url.pathname !== "/share-target") return;

  event.respondWith(
    (async () => {
      try {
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
