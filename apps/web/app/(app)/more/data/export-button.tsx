"use client";

import { useState } from "react";

// A button rather than a plain link, so a failed export says why instead of saving an error page.
export function ExportButton() {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setMessage("Collecting your data...");
    try {
      const res = await fetch("/more/data/export", { cache: "no-store" });
      const type = res.headers.get("content-type") ?? "";
      if (!res.ok) return setMessage(type.startsWith("text/plain") ? await res.text() : "The export failed. Try again in a moment.");
      if (!type.includes("json")) return setMessage("Your session has ended. Sign in again."); // sent to /login
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? "my-data.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
      setMessage("Downloaded. Check your downloads folder.");
    } catch {
      setMessage("Couldn't reach the server. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" disabled={busy} onClick={download} className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        Download my data
      </button>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </>
  );
}
