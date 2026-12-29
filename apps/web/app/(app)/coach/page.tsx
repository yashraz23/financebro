import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ApiError, apiGet, type ChatMessage } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { CoachChat } from "./coach-chat";

export const metadata: Metadata = { title: "Coach" };

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-8">
      <h1 className="text-2xl font-bold">Coach</h1>
      <Suspense fallback={<p role="status">Loading your chat...</p>}>
        <Chat />
      </Suspense>
    </main>
  );
}

async function Chat() {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  let history: ChatMessage[];
  try {
    history = await apiGet<ChatMessage[]>("/coach/messages", session.accessToken);
  } catch (error) {
    return <p role="alert">{error instanceof ApiError ? error.message : "Something went wrong."}</p>;
  }
  return <CoachChat initial={history} />;
}
