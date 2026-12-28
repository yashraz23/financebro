"use client";

import { useState, useSyncExternalStore, useTransition, type FormEvent } from "react";
import { markBillPaid } from "@/app/(app)/actions";
import type { Alert, NotificationSettings } from "@/lib/api";
import { runAction } from "@/lib/run-action";
import { forgetDevice, markAllRead, markRead, removeDevice, saveDevice, sendTest, stopAll, updateSettings } from "./actions";

const button = "rounded-md border-2 border-current px-3 py-2 text-sm font-bold disabled:opacity-60";
const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";

type PushState = "unsupported" | "iphone-install" | "denied" | "default" | "granted";

function pushState(): PushState {
  if (typeof window === "undefined") return "unsupported";
  const standalone = window.matchMedia?.("(display-mode: standalone)").matches;
  // iPadOS Safari says it's a Mac; a touch screen gives it away.
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    return ios && !standalone ? "iphone-install" : "unsupported";
  }
  return Notification.permission as PushState;
}

const noop = () => () => {};

function sameKey(a: ArrayBuffer | null | undefined, b: Uint8Array): boolean {
  if (!a) return true; // the browser doesn't say: assume it's ours
  const x = new Uint8Array(a);
  return x.length === b.length && x.every((v, i) => v === b[i]);
}

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export function NotificationsView({ alerts, settings }: { alerts: Alert[]; settings: NotificationSettings }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  const state = useSyncExternalStore(noop, pushState, () => "unsupported" as PushState);
  const unread = alerts.filter((a) => !a.read_at).length;

  const act = (run: () => Promise<{ ok: true; data: unknown } | { ok: false; error: string }>, done: string) =>
    start(async () => {
      const r = await runAction(run);
      setMessage(r.ok ? done : r.error);
    });

  const turnOnHere = () =>
    start(async () => {
      if (!settings.vapid_public_key) return setMessage("Notifications aren't set up on this server yet.");
      try {
        const permission = await Notification.requestPermission();
        if (permission === "default") {
          setMessage("You closed the question without answering. Tap Turn on again when you're ready.");
          return;
        }
        if (permission !== "granted") {
          setMessage("Notifications are blocked for this site. Turn them on in your browser's site settings, or use email instead.");
          return;
        }
        const reg = await navigator.serviceWorker.ready;
        const serverKey = keyBytes(settings.vapid_public_key);
        // A subscription made for an older server key can't be reused: drop it, then subscribe again.
        const old = await reg.pushManager.getSubscription();
        if (old && !sameKey(old.options.applicationServerKey, serverKey)) {
          await runAction(() => forgetDevice(old.endpoint));
          await old.unsubscribe();
        }
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: serverKey });
        const json = sub.toJSON() as { endpoint?: string; keys?: { p256dh?: string; auth?: string } };
        if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) throw new Error("no subscription");
        const r = await runAction(() =>
          saveDevice({ endpoint: json.endpoint!, keys: { p256dh: json.keys!.p256dh!, auth: json.keys!.auth! }, device_label: navigator.userAgent.includes("Mobile") ? "Phone" : "Computer" }),
        );
        setMessage(r.ok ? "Notifications are on for this device." : r.error);
      } catch {
        setMessage("This browser couldn't turn on notifications. Try again, or use email instead.");
      }
    });

  const turnOffHere = () =>
    start(async () => {
      try {
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.getSubscription();
        if (sub) {
          await runAction(() => forgetDevice(sub.endpoint));
          await sub.unsubscribe();
        }
        setMessage("Notifications are off for this device.");
      } catch {
        setMessage("Couldn't turn off notifications on this device. Try again.");
      }
    });

  const onQuiet = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const startAt = String(data.get("start") ?? "");
    const endAt = String(data.get("end") ?? "");
    if (!startAt && !endAt) return act(() => updateSettings({ clear_quiet_hours: true }), "Quiet hours are off.");
    if (!startAt || !endAt) return setMessage("Give quiet hours both a start and an end, or clear both to turn them off.");
    if (startAt === endAt) return setMessage("Quiet hours need different start and end times.");
    act(() => updateSettings({ quiet_hours_start: startAt, quiet_hours_end: endAt }), `No pushes from ${startAt} to ${endAt}.`);
  };

  return (
    <div className="flex flex-col gap-6">
      <section aria-labelledby="notices" className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="notices" className="text-lg font-bold">Notices{unread ? ` (${unread} new)` : ""}</h2>
          {unread > 0 && (
            <button type="button" className={button} disabled={pending} onClick={() => act(() => markAllRead(), "All marked as read.")}>
              Mark all as read
            </button>
          )}
        </div>
        {alerts.length === 0 ? (
          <p className="text-sm">No notices yet. We check your bills and your Runway every morning at 8.</p>
        ) : (
          <ul className="flex flex-col gap-2" data-testid="notices">
            {alerts.map((a) => (
              <li key={a.id} className={`flex flex-col gap-1 rounded-md bg-card px-4 py-3 ${a.read_at ? "opacity-75" : ""}`}>
                <p className="font-bold">
                  {a.status && a.status !== "clear" ? <span className="mr-2 rounded border-2 px-1 text-xs uppercase" style={{ borderColor: a.status === "trouble" ? "var(--trouble)" : "var(--sign-yellow)" }}>{a.status}</span> : null}
                  {a.title}
                </p>
                <p className="text-sm">{a.body}</p>
                <p className="text-xs">{a.local_date}{a.read_at ? " · read" : " · new"}</p>
                <div className="flex flex-wrap gap-3">
                  {a.type === "bill_checkin" && a.bill_id && a.due_on && (
                    <button type="button" className="text-sm underline underline-offset-4" disabled={pending}
                      onClick={() =>
                        start(async () => {
                          const r = await runAction(() => markBillPaid(a.bill_id!, a.due_on!));
                          setMessage(
                            r.ok
                              ? `Marked paid for ${a.due_on}` +
                                  (r.data.transaction_id ? " and recorded the payment." : " (no payment recorded: no amount, or your balance already includes it).")
                              : r.error,
                          );
                        })
                      }>
                      It went through: mark it paid
                    </button>
                  )}
                  {!a.read_at && (
                    <button type="button" className="text-sm underline underline-offset-4" disabled={pending} onClick={() => act(() => markRead(a.id), "Marked as read.")}>
                      Mark as read
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="push" className="flex flex-col gap-2 rounded-md bg-card p-4">
        <h2 id="push" className="text-lg font-bold">Notifications on this device</h2>
        {!settings.push_available ? (
          <p className="text-sm">Push notifications aren&apos;t set up on this server yet. Notices still show here and on your Runway.</p>
        ) : state === "iphone-install" ? (
          <p className="text-sm">On iPhone and iPad, add this app to your Home Screen first (Share, then Add to Home Screen), then open it from there.</p>
        ) : state === "unsupported" ? (
          <p className="text-sm">This browser can&apos;t show notifications. Use email instead, or another browser.</p>
        ) : state === "denied" ? (
          <p className="text-sm">Notifications are blocked for this site. Turn them on in your browser&apos;s site settings, or use email instead.</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            <button type="button" className="rounded-md bg-sign-yellow px-4 py-2 font-bold text-asphalt disabled:opacity-60" disabled={pending} onClick={turnOnHere}>
              Turn on notifications on this device
            </button>
            <button type="button" className={button} disabled={pending} onClick={turnOffHere}>Turn off on this device</button>
          </div>
        )}
        <p className="text-sm">{settings.devices.length === 0 ? "No devices get push notifications." : settings.devices.length === 1 ? "1 device gets push notifications." : `${settings.devices.length} devices get push notifications.`} At most 2 a day.</p>
        {settings.devices.length > 0 && (
          <ul className="flex flex-col gap-1" data-testid="devices">
            {settings.devices.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                <span>{d.label ?? "A device"}, added {d.created_at.slice(0, 10)}</span>
                <button type="button" className="underline underline-offset-4" disabled={pending}
                  onClick={() => act(() => removeDevice(d.id), "That device won't get notifications any more.")}>
                  Remove {d.label ?? "device"}
                </button>
              </li>
            ))}
          </ul>
        )}
        <label className="flex items-start gap-2">
          <input type="checkbox" className="mt-1 size-5" checked={settings.notify_show_amounts} disabled={pending}
            onChange={(e) => act(() => updateSettings({ notify_show_amounts: e.target.checked }), e.target.checked ? "Notifications will show amounts and names." : "Notifications won't show amounts or names.")} />
          <span>Show amounts and bill names in notifications. Lock screens can be seen by others, so this is off unless you turn it on.</span>
        </label>
      </section>

      <section aria-labelledby="email" className="flex flex-col gap-2 rounded-md bg-card p-4">
        <h2 id="email" className="text-lg font-bold">Email</h2>
        {settings.email_available ? (
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1 size-5" checked={settings.notify_email} disabled={pending}
              onChange={(e) => act(() => updateSettings({ notify_email: e.target.checked }), e.target.checked ? "Reminder emails are on." : "Reminder emails are off.")} />
            <span>Email me my notices (one email each morning when there&apos;s something new).</span>
          </label>
        ) : (
          <p className="text-sm">Reminder emails aren&apos;t set up on this server yet.</p>
        )}
      </section>

      <section aria-labelledby="quiet" className="flex flex-col gap-2 rounded-md bg-card p-4">
        <h2 id="quiet" className="text-lg font-bold">Quiet hours</h2>
        <form onSubmit={onQuiet} className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1"><span className="text-sm font-bold">From</span>
            <input name="start" type="time" defaultValue={settings.quiet_hours_start?.slice(0, 5) ?? ""} className={field} /></label>
          <label className="flex flex-col gap-1"><span className="text-sm font-bold">To</span>
            <input name="end" type="time" defaultValue={settings.quiet_hours_end?.slice(0, 5) ?? ""} className={field} /></label>
          <button type="submit" className={button} disabled={pending}>Save quiet hours</button>
        </form>
        <p className="text-sm">No pushes in quiet hours; notices still arrive here. Clear both times to turn quiet hours off. Your time zone: {settings.time_zone ?? "not set (UTC)"}.</p>
      </section>

      <section className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={pending} onClick={() => act(() => sendTest(), "Sent a test notice.")}>Send me a test notice</button>
        <button type="button" className={button} disabled={pending} onClick={() => act(() => stopAll(), "All push and email notifications are off. Notices still show in the app.")}>Stop all notifications</button>
      </section>
      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="notifications-message">{message}</p>
    </div>
  );
}
