"use client";

import { useState, useTransition, type FormEvent } from "react";
import type { Memory } from "@/lib/api";
import { runAction } from "@/lib/run-action";
import { addMemory, changeMemory, deleteMemory } from "../../coach/actions";

const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";
const button = "rounded-md border-2 border-current px-3 py-2 text-sm font-bold disabled:opacity-60";

export function MemoryView({ items }: { items: Memory[] }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  const act = (run: () => Promise<{ ok: true; data: unknown } | { ok: false; error: string }>, done: string) =>
    start(async () => {
      const r = await runAction(run);
      setMessage(r.ok ? done : r.error);
    });

  const onAdd = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const key = String(data.get("key") ?? "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
    const value = String(data.get("value") ?? "").trim();
    if (!key || !value) return setMessage("Give it a short name and what to remember.");
    act(() => addMemory(key, value), "Saved.");
    form.reset();
  };

  return (
    <div className="flex flex-col gap-4">
      {items.length === 0 ? (
        <p className="text-sm">Nothing yet. Tell the Coach a goal, or add one below.</p>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="memories">
          {items.map((m) => (
            <li key={m.id} className="flex flex-col gap-2 rounded-md bg-card px-4 py-3">
              <form className="flex flex-col gap-2" onSubmit={(e) => {
                e.preventDefault();
                const value = String(new FormData(e.currentTarget).get("value") ?? "").trim();
                if (value) act(() => changeMemory(m.id, value), "Changed.");
              }}>
                <label className="flex flex-col gap-1">
                  <span className="text-sm font-bold">{m.key.replace(/_/g, " ")}</span>
                  <input name="value" defaultValue={m.value} maxLength={300} className={field} />
                </label>
                <div className="flex flex-wrap gap-2">
                  <button type="submit" className={button} disabled={pending}>Save change</button>
                  <button type="button" className={button} disabled={pending} onClick={() => act(() => deleteMemory(m.id), "Deleted.")}>Delete {m.key.replace(/_/g, " ")}</button>
                </div>
              </form>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={onAdd} className="flex flex-col gap-2 rounded-md bg-card p-4">
        <p className="font-bold">Add something</p>
        <label className="flex flex-col gap-1"><span className="text-sm">Name (e.g. savings goal)</span><input name="key" maxLength={40} className={field} /></label>
        <label className="flex flex-col gap-1"><span className="text-sm">What to remember</span><input name="value" maxLength={300} className={field} /></label>
        <button type="submit" className={`${button} self-start`} disabled={pending}>Remember this</button>
      </form>
      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="memory-message">{message}</p>
    </div>
  );
}
