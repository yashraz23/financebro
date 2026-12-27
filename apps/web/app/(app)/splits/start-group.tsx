"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition, type FormEvent } from "react";
import { runAction } from "@/lib/run-action";
import { createGroup } from "./actions";
import { KIND_LABEL } from "./words";

const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";

export function StartGroup({ defaultName, collapsed = false }: { defaultName: string; collapsed?: boolean }) {
  const router = useRouter();
  const [open, setOpen] = useState(!collapsed);
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="self-start rounded-md border-2 border-current px-4 py-2 font-bold">
        Start another group
      </button>
    );
  }

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const name = String(data.get("name") ?? "").trim();
    start(async () => {
      const r = await runAction(() =>
        createGroup({ name, kind: String(data.get("kind")), my_name: String(data.get("my_name") ?? "").trim() }),
      );
      if (!r.ok) {
        setMessage(r.error);
        return;
      }
      router.push(`/splits/${r.data.id}`);
    });
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3 rounded-md bg-card p-4" aria-labelledby="start-group">
      <h2 id="start-group" className="text-lg font-bold">Start a group</h2>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Group name</span>
        <input name="name" required maxLength={80} placeholder="Maple St flat" className={field} />
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">What kind of group</span>
        <select name="kind" defaultValue="roommates" className={field}>
          {Object.entries(KIND_LABEL).map(([value, label]) => (
            <option key={value} value={value}>{label === "Group" ? "Something else" : label}</option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        <span className="font-bold">Your name in the group</span>
        <input name="my_name" required maxLength={60} defaultValue={defaultName} autoComplete="given-name" className={field} />
        <span className="text-sm">Other members see this name. You can add everyone else next.</span>
      </label>
      <button type="submit" disabled={pending} className="rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt disabled:opacity-60">
        {pending ? "Starting..." : "Start the group"}
      </button>
      <p role="status" aria-live="polite" className="min-h-6 text-sm">{message}</p>
    </form>
  );
}
