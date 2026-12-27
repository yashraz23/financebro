import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { WakingUp } from "@/components/waking-up";
import { ApiError, apiGet, type Account, type Group } from "@/lib/api";
import { getSignedIn } from "@/lib/supabase/server";
import { GroupView } from "./group-view";

export const metadata: Metadata = { title: "Group" };

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

// One group's shared costs (SPEC §7.2). Params are request data under Cache Components; loading.tsx
// is the Suspense boundary, and a refresh (coming back to the app) keeps the page on screen.
export default async function GroupPage({ params }: PageProps<"/splits/[groupId]">) {
  const { groupId } = await params;
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <Link href="/splits" className="self-start text-sm underline underline-offset-4">
        All groups
      </Link>
      <GroupSection groupId={groupId} />
    </main>
  );
}

function NotAvailable() {
  return (
    <section role="alert" className="flex flex-col gap-2 rounded-md bg-card p-4">
      <h1 className="text-xl font-bold">This group isn&apos;t available to you</h1>
      <p>You may have left it, or been removed. Anything you added stays with the group.</p>
      <Link href="/splits" className="self-start underline underline-offset-4">
        Back to your groups
      </Link>
    </section>
  );
}

async function GroupSection({ groupId }: { groupId: string }) {
  const session = await getSignedIn();
  if (!session) redirect("/login");
  if (!UUID_RE.test(groupId)) return <NotAvailable />;
  let group: Group;
  let accounts: Account[];
  try {
    [group, accounts] = await Promise.all([
      apiGet<Group>(`/groups/${groupId}`, session.accessToken),
      apiGet<Account[]>("/accounts", session.accessToken),
    ]);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return <NotAvailable />;
    if (error instanceof ApiError && error.status === null) {
      return <WakingUp apiUrl={process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"} />;
    }
    return (
      <section role="alert" className="rounded-md border-2 border-trouble bg-card p-4">
        <h1 className="font-bold">Couldn&apos;t load this group</h1>
        <p>{error instanceof ApiError ? error.message : "Something went wrong."} Try again in a moment.</p>
      </section>
    );
  }
  return <GroupView group={group} accounts={accounts} />;
}
