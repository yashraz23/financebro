"use client";

import { useEffect } from "react";

// Registers public/sw.js, which only handles Android's share sheet (it caches nothing).
export function ServiceWorker() {
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" }).catch(() => {
      // Sharing from other apps just won't be offered; upload and paste still work.
    });
  }, []);
  return null;
}
