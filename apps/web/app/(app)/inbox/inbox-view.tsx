"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useTransition, type DragEvent } from "react";
import { answerHold, discardUpload } from "@/app/(app)/actions";
import type { Inbox, InboxUpload, OldHold } from "@/lib/api";
import { PrepError, prepareImage } from "@/lib/image-prep";
import { formatMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";
import { ProposalCard } from "./proposal-card";

const SHARE_CACHE = "share-target";
const SHARE_KEY = "/shared-image";
const SHARE_MAX_AGE_MS = 10 * 60 * 1000;

const READ_ERRORS: Record<string, string> = {
  reader_unavailable: "Screenshot reading isn't set up yet. You can add it by hand.",
  reader_failed: "We couldn't read this one. Try again, or add it by hand.",
  reader_timeout: "Reading took too long. Try again, or add it by hand.",
  unreadable_reply: "We couldn't make sense of this screenshot. Try a clearer one, or add it by hand.",
};

type Notice = { text: string; retry?: Blob };

export function InboxView({ inbox }: { inbox: Inbox }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [dragging, setDragging] = useState(false);
  const [doneLog, setDoneLog] = useState<string[]>([]);
  // A screenshot shared from another app waits here until the user says to read it: any website
  // can post an image to the share target, so nothing is read without a tap.
  const [shared, setShared] = useState<{ blob: Blob; url: string } | null>(null);
  const onDone = useCallback((message: string) => setDoneLog((log) => [message, ...log].slice(0, 5)), []);
  const input = useRef<HTMLInputElement>(null);
  const working = useRef(false);

  const send = useCallback(
    async (file: Blob, force = false) => {
      if (working.current) return;
      working.current = true;
      setNotice(null);
      let slow: ReturnType<typeof setTimeout> | undefined;
      try {
        setBusy("Getting your screenshot ready...");
        const image = await prepareImage(file);
        setBusy("Reading your screenshot...");
        slow = setTimeout(
          () => setBusy("Still reading. If the server was asleep, this can take about a minute."),
          8000,
        );
        const res = await fetch(`/inbox/upload${force ? "?force=1" : ""}`, {
          method: "POST",
          headers: { "Content-Type": "image/jpeg" },
          body: image,
        });
        const body = (await res.json().catch(() => ({}))) as { status?: string; detail?: unknown };
        if (!res.ok) {
          setNotice({ text: typeof body.detail === "string" ? body.detail : "Something went wrong. Try again in a moment." });
        } else if (body.status === "already_added") {
          setNotice({ text: "Something from this screenshot was already added.", retry: file });
        } else if (body.status === "in_inbox") {
          setNotice({ text: "That screenshot is already in your inbox below." });
        } else {
          setNotice({ text: "Done. Check what we found below; nothing is added until you say so." });
        }
        router.refresh();
      } catch (error) {
        const offline = typeof navigator !== "undefined" && navigator.onLine === false;
        setNotice({
          text:
            error instanceof PrepError
              ? error.message
              : offline
                ? "You're offline. Try again when you reconnect."
                : "Something went wrong. Try again in a moment.",
        });
      } finally {
        if (slow) clearTimeout(slow);
        setBusy(null);
        working.current = false;
      }
    },
    [router],
  );

  // Paste a screenshot anywhere on the page.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const file = Array.from(e.clipboardData?.files ?? []).find((f) => f.type.startsWith("image/"));
      if (file) {
        e.preventDefault();
        void send(file);
      }
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [send]);

  // A screenshot shared from another app (Android), kept on this device by the service worker.
  useEffect(() => {
    const share = new URLSearchParams(window.location.search).get("share");
    if (!share) return;
    window.history.replaceState(null, "", "/inbox");
    if (share === "retry") {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-off message from the URL
      setNotice({ text: "The shared screenshot didn't reach the app. Open the app once, then share again, or upload it here." });
      return;
    }
    if (!("caches" in window)) return;
    void (async () => {
      const cache = await caches.open(SHARE_CACHE);
      const stashed = await cache.match(SHARE_KEY);
      await caches.delete(SHARE_CACHE); // read once, then gone
      if (!stashed) return;
      const at = Number(stashed.headers.get("X-Stashed-At") ?? "0");
      if (Date.now() - at > SHARE_MAX_AGE_MS) return;
      const blob = await stashed.blob();
      setShared({ blob, url: URL.createObjectURL(blob) });
    })();
  }, []);

  useEffect(() => () => (shared ? URL.revokeObjectURL(shared.url) : undefined), [shared]);

  const onDrop = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    setDragging(false);
    const file = Array.from(e.dataTransfer.files).find((f) => f.type.startsWith("image/"));
    if (file) void send(file);
    else setNotice({ text: "Drop an image file, like a screenshot." });
  };

  const waiting = inbox.uploads.filter((u) => u.proposals.length > 0 || u.status === "reading");
  const recent = inbox.uploads.filter((u) => !(u.proposals.length > 0 || u.status === "reading"));
  const { used, limit } = inbox.allowance;

  return (
    <div className="flex flex-col gap-5">
      <section
        aria-labelledby="add-shot"
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex flex-col gap-3 rounded-md border-2 border-dashed p-4 ${dragging ? "border-sign-yellow bg-card" : "border-current/30"}`}
      >
        <h2 id="add-shot" className="text-lg font-bold">
          Add a screenshot
        </h2>
        <p>Screenshot a payment, a receipt or your bank app. We read it and suggest what to add; nothing is saved until you confirm.</p>
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => input.current?.click()}
            disabled={busy !== null}
            className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60"
          >
            Upload a screenshot
          </button>
          <span className="text-sm opacity-80">or paste it here, or drag it in</span>
          <input
            ref={input}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/*"
            className="sr-only"
            aria-label="Choose a screenshot"
            tabIndex={-1}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void send(file);
            }}
          />
        </div>
        <p className="text-sm opacity-80">
          {used} of {limit} screenshot reads used this month.{" "}
          {used >= limit ? (
            <Link href="/add" className="underline underline-offset-4">
              Add it by hand
            </Link>
          ) : null}
        </p>
        <p role="status" aria-live="polite" className="min-h-6 font-bold">
          {busy}
        </p>
        {notice ? (
          <div role="alert" className="flex flex-wrap items-center gap-3">
            <span>{notice.text}</span>
            {notice.retry ? (
              <button type="button" onClick={() => void send(notice.retry as Blob, true)} className="underline underline-offset-4">
                Read it again anyway
              </button>
            ) : null}
          </div>
        ) : null}
      </section>

      <ul aria-label="Just done" aria-live="polite" className="flex flex-col gap-1">
        {doneLog.map((m, i) => (
          <li key={`${i}-${m}`} className="rounded-md bg-card px-3 py-2 font-bold">
            {m}
          </li>
        ))}
      </ul>

      {shared ? (
        <section aria-labelledby="shared-shot" className="flex flex-col gap-3 rounded-md border-2 border-sign-yellow bg-card p-4">
          <h2 id="shared-shot" className="font-bold">
            Read this shared screenshot?
          </h2>
          {/* eslint-disable-next-line @next/next/no-img-element -- a local preview, never uploaded until you tap */}
          <img src={shared.url} alt="The screenshot you shared" className="max-h-56 w-auto self-start rounded border border-current/20 object-contain" />
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => {
                const { blob } = shared;
                setShared(null);
                void send(blob);
              }}
              className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60"
            >
              Read this screenshot
            </button>
            <button type="button" onClick={() => setShared(null)} className="rounded-md border-2 border-current/40 px-4 py-3 font-bold">
              Don&apos;t read it
            </button>
          </div>
        </section>
      ) : null}

      {inbox.old_holds.length > 0 ? <OldHolds holds={inbox.old_holds} /> : null}

      {waiting.length === 0 ? (
        <section className="rounded-md bg-card p-4">
          <h2 className="font-bold">Nothing waiting</h2>
          <p>When you add a screenshot, what we read from it shows up here for you to check.</p>
        </section>
      ) : (
        <section aria-labelledby="waiting" className="flex flex-col gap-4">
          <h2 id="waiting" className="text-lg font-bold">
            Waiting for you
          </h2>
          {waiting.map((u) => (
            <UploadCard key={u.id} upload={u} inbox={inbox} onDone={onDone} />
          ))}
        </section>
      )}

      {recent.length > 0 ? (
        <section aria-labelledby="recent" className="flex flex-col gap-2">
          <h2 id="recent" className="text-lg font-bold">
            Recent screenshots
          </h2>
          <ul className="flex flex-col gap-2">
            {recent.map((u) => (
              <li key={u.id} className="rounded-md bg-card px-4 py-3">
                <RecentLine upload={u} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <details className="rounded-md bg-card px-4 py-3">
        <summary className="cursor-pointer font-bold">Who sees my screenshots?</summary>
        <div className="mt-2 flex flex-col gap-2 text-sm">
          <p>
            Your screenshot is read by Google&apos;s Gemini model, reached through OpenRouter. Google doesn&apos;t keep it, except
            that its safety systems may keep a flagged image for up to 90 days to check for abuse. It isn&apos;t used for training.
          </p>
          <p>
            Location and other hidden data are removed on your device before upload. We delete the image as soon as you add or
            discard what was in it, and always within 24 hours. Full card and account numbers are never saved.
          </p>
          <p>On iPhone, upload or paste a screenshot. On Android, once the app is installed you can share a screenshot straight to it.</p>
        </div>
      </details>
    </div>
  );
}

function notAdded(u: InboxUpload): string | null {
  const parts = [];
  if (u.declined_count) parts.push(`${u.declined_count} declined payment${u.declined_count > 1 ? "s" : ""}`);
  if (u.request_count) parts.push(`${u.request_count} payment request${u.request_count > 1 ? "s" : ""}`);
  return parts.length ? `Not added: ${parts.join(" and ")}. Nothing moved, so they don't count as spending.` : null;
}

function UploadCard({ upload, inbox, onDone }: { upload: InboxUpload; inbox: Inbox; onDone: (m: string) => void }) {
  const [message, setMessage] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const deletes = new Date(upload.image_deleted_by).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
  const skipped = notAdded(upload);
  return (
    <article className="flex flex-col gap-3 rounded-md border border-current/20 bg-card p-4" aria-label="Screenshot">
      <div className="flex flex-col gap-3 sm:flex-row">
        {upload.has_image ? (
          <a href={`/inbox/image/${upload.id}`} target="_blank" rel="noreferrer" className="self-start">
            {/* A plain img: the picture must never pass through an image cache or optimiser. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`/inbox/image/${upload.id}`}
              alt="Your screenshot (opens full size)"
              className="max-h-56 w-auto rounded border border-current/20 object-contain"
              loading="lazy"
            />
          </a>
        ) : null}
        <div className="flex flex-col gap-1 text-sm">
          <p className="font-bold">
            {upload.status === "reading"
              ? "Reading..."
              : `${upload.proposals.length} found to check`}
          </p>
          {skipped ? <p>{skipped}</p> : null}
          {upload.dropped ? <p>{upload.dropped} more lines were left out. Add them by hand if they matter.</p> : null}
          <p className="opacity-80">
            {upload.has_image ? `The image is deleted once you've dealt with everything below, and by ${deletes} at the latest.` : "The image has been deleted."}
          </p>
          <button
            type="button"
            disabled={pending}
            onClick={() =>
              start(async () => {
                const result = await runAction(() => discardUpload(upload.id));
                if (result.ok) onDone("Discarded everything from that screenshot. Its image is deleted.");
                setMessage(result.ok ? null : result.error);
              })
            }
            className="self-start underline underline-offset-4 disabled:opacity-60"
          >
            Discard everything from this screenshot
          </button>
          <p role="status" aria-live="polite">
            {message}
          </p>
        </div>
      </div>
      {upload.proposals.map((p) => (
        <ProposalCard key={p.id} proposal={p} accounts={inbox.accounts} groups={inbox.split_groups} onDone={onDone} />
      ))}
    </article>
  );
}

function RecentLine({ upload }: { upload: InboxUpload }) {
  const when = new Date(upload.created_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const text =
    upload.status === "failed"
      ? (READ_ERRORS[upload.error_code ?? ""] ?? READ_ERRORS.reader_failed)
      : upload.status === "not_financial"
        ? "This didn't look like a payment or bank screen, so nothing was added. The image is deleted."
        : "Done. The image is deleted.";
  const skipped = notAdded(upload);
  return (
    <p className="text-sm">
      <span className="font-bold">{when}:</span> {text} {skipped}
      {upload.status === "failed" ? (
        <>
          {" "}
          <Link href="/add" className="underline underline-offset-4">
            Add it by hand
          </Link>
        </>
      ) : null}
    </p>
  );
}

function OldHolds({ holds }: { holds: OldHold[] }) {
  const [message, setMessage] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const answer = (id: string, wentThrough: boolean) =>
    start(async () => {
      const result = await runAction(() => answerHold(id, wentThrough));
      setMessage(result.ok ? (wentThrough ? "Marked as gone through." : "Hold removed.") : result.error);
    });
  return (
    <section aria-labelledby="holds" className="flex flex-col gap-2 rounded-md border-2 border-sign-yellow bg-card p-4">
      <h2 id="holds" className="font-bold">
        Did these go through?
      </h2>
      <p className="text-sm">These pending holds are over a week old. Holds often drop off without a final charge.</p>
      <ul className="flex flex-col gap-3">
        {holds.map((h) => (
          <li key={h.id} className="flex flex-col gap-2">
            <span>
              Pending {formatMinor(h.amount_minor, h.currency)} {h.merchant ? `at ${h.merchant}` : ""} on {h.date} ({h.account_name})
            </span>
            <span className="flex flex-wrap gap-2">
              <button type="button" disabled={pending} onClick={() => answer(h.id, true)} className="rounded-md border-2 border-current/40 px-3 py-2 font-bold">
                Yes, it went through
              </button>
              <button type="button" disabled={pending} onClick={() => answer(h.id, false)} className="rounded-md border-2 border-current/40 px-3 py-2 font-bold">
                No, remove the hold
              </button>
            </span>
          </li>
        ))}
      </ul>
      <p role="status" aria-live="polite" className="min-h-6">
        {message}
      </p>
    </section>
  );
}
