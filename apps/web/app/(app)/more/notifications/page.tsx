import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { WakingUp } from "@/components/waking-up";
import { ApiError, apiGet, type Alert, type NotificationSettings } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { NotificationsView } from "./notifications-view";

export const metadata: Metadata = { title: "Notifications" };

// SPEC §7.3: reminders 7, 3 and 1 days before a bill and on the day, and a warning when money
// looks Tight. In-app always; push and email are the user's choice.
export default function NotificationsPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <Link href="/more" className="self-start text-sm underline underline-offset-4">More</Link>
      <h1 className="text-2xl font-bold">Notifications</h1>
      <Suspense fallback={<p role="status">Loading your notices...</p>}>
        <Section />
      </Suspense>
    </main>
  );
}

async function Section() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let alerts: Alert[];
  let settings: NotificationSettings;
  try {
    [alerts, settings] = await Promise.all([
      apiGet<Alert[]>("/alerts?limit=50", session.accessToken),
      apiGet<NotificationSettings>("/notifications/settings", session.accessToken),
    ]);
  } catch (error) {
    if (error instanceof ApiError && error.status === null) {
      return <WakingUp apiUrl={process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"} />;
    }
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return <NotificationsView alerts={alerts} settings={settings} />;
}
