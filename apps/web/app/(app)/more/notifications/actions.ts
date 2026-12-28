"use server";

// Notices and notification settings (SPEC §7.3). Each action runs as the signed-in user.
import { refresh } from "next/cache";
import { apiDeleteFor, apiPatch, apiPost, type NotificationSettings } from "@/lib/api";
import { withSession, type ActionResult } from "@/lib/with-session";

async function mutate<T>(run: (token: string) => Promise<T>): Promise<ActionResult<T>> {
  const result = await withSession(run);
  if (result.ok) refresh();
  return result;
}

export async function markRead(alertId: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost(`/alerts/${encodeURIComponent(alertId)}/read`, t, {}));
}

export async function markAllRead(): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost("/alerts/read-all", t, {}));
}

export async function updateSettings(input: {
  notify_push?: boolean;
  notify_email?: boolean;
  notify_show_amounts?: boolean;
  quiet_hours_start?: string;
  quiet_hours_end?: string;
  clear_quiet_hours?: boolean;
  time_zone?: string;
}): Promise<ActionResult<NotificationSettings>> {
  return mutate((t) => apiPatch<NotificationSettings>("/notifications/settings", t, input));
}

export async function saveDevice(sub: {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  device_label: string;
}): Promise<ActionResult<{ id: string }>> {
  return mutate((t) => apiPost<{ id: string }>("/push/subscriptions", t, sub));
}

export async function forgetDevice(endpoint: string): Promise<ActionResult<{ removed: number }>> {
  return mutate((t) => apiPost<{ removed: number }>("/push/subscriptions/forget", t, { endpoint }));
}

export async function removeDevice(id: string): Promise<ActionResult<unknown>> {
  return mutate((t) => apiDeleteFor(`/push/subscriptions/${encodeURIComponent(id)}`, t));
}

export async function stopAll(): Promise<ActionResult<unknown>> {
  return mutate((t) => apiPost("/notifications/stop-all", t, {}));
}

export async function sendTest(): Promise<ActionResult<{ devices: number; pushed: number }>> {
  return mutate((t) => apiPost<{ devices: number; pushed: number }>("/notifications/test", t, {}));
}
