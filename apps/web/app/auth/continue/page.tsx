"use client";

import { useEffect } from "react";
import { readInvite } from "@/lib/invite-stash";

// After an emailed confirmation link: back to an invite this browser was holding, else the Runway.
// A full page load, like the server redirect it replaces, so the app starts fresh with the new
// session.
export default function ContinuePage() {
  useEffect(() => {
    window.location.replace(readInvite() ? "/join" : "/");
  }, []);
  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center gap-3 px-4 py-10">
      <h1 className="text-2xl font-bold">Email confirmed</h1>
      <p role="status">Taking you on... If you were joining a group, you can also open the invite link again.</p>
    </main>
  );
}
