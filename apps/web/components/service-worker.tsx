"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

const CACHE = "share-target";
const KEY = "/shared-image";
const MAX_AGE_MS = 10 * 60 * 1000;

// Registers public/sw.js, which only handles Android's share sheet (it caches nothing). If a shared
// screenshot is waiting (for example the user had to sign in first, which loses the Inbox link),
// it opens the Inbox so the user can decide about it; an old one is deleted.
export function ServiceWorker() {
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" }).catch(() => {
      // Sharing from other apps just won't be offered; upload and paste still work.
    });
  }, []);

  useEffect(() => {
    if (!("caches" in window) || pathname === "/inbox") return;
    void (async () => {
      if (!(await caches.has(CACHE))) return;
      const stashed = await (await caches.open(CACHE)).match(KEY);
      const at = Number(stashed?.headers.get("X-Stashed-At") ?? "0");
      if (!stashed || Date.now() - at > MAX_AGE_MS) {
        await caches.delete(CACHE);
        return;
      }
      // Once per shared image: if the Inbox can't load, the rest of the app must stay usable.
      if (sessionStorage.getItem("share-offered") === String(at)) return;
      sessionStorage.setItem("share-offered", String(at));
      router.push("/inbox?share=1");
    })();
  }, [pathname, router]);

  return null;
}
