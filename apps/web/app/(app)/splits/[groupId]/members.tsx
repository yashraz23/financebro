"use client";

import { useState, useTransition, type FormEvent } from "react";
import type { Group, Member } from "@/lib/api";
import { runAction } from "@/lib/run-action";
import { addGuest, deleteGuest, makeInvite, removeMember, revokeInvite, updateMember } from "../actions";

const field = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";
const linkButton = "rounded px-1 py-1 text-sm underline underline-offset-4 disabled:opacity-60";

const STATUS_WORDS: Record<Member["status"], string> = {
  you: "you",
  joined: "joined",
  guest: "not joined yet",
  left: "left",
};

// SPEC §7.2: add people by name before they join, then invite them by link. A link is for one
// seat, works once, and lasts 7 days; the person who joins keeps everything added for that name.
export function Members({ group }: { group: Group }) {
  const [pending, start] = useTransition();
  const [message, setMessage] = useState<string | null>(null);
  const [link, setLink] = useState<{ memberId: string; url: string } | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);

  const run = (fn: () => Promise<{ ok: true; data: unknown } | { ok: false; error: string }>, done: string) =>
    start(async () => {
      const r = await runAction(fn);
      setMessage(r.ok ? done : r.error);
    });

  const invite = (m: Member) =>
    start(async () => {
      const r = await runAction(() => makeInvite(group.id, m.id));
      if (!r.ok) return setMessage(r.error);
      setLink({ memberId: m.id, url: `${window.location.origin}/join#${r.data.token}` });
      setMessage(`Made a link for ${m.display_name}.`);
    });

  const onAdd = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const name = String(new FormData(form).get("name") ?? "").trim();
    start(async () => {
      const r = await runAction(() => addGuest(group.id, name));
      setMessage(r.ok ? `Added ${name}. You can split costs with them now, and invite them when you're ready.` : r.error);
      if (r.ok) form.reset();
    });
  };

  return (
    <section aria-labelledby="members" className="flex flex-col gap-2">
      <h2 id="members" className="text-lg font-bold">People</h2>
      <ul className="flex flex-col gap-2" data-testid="members">
        {group.members.map((m) => (
          <li key={m.id} className="flex flex-col gap-2 rounded-md bg-card px-4 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong>{m.display_name}</strong>
                <span className="text-sm">
                  {" "}
                  · {STATUS_WORDS[m.status]}
                  {m.role === "owner" ? " · owner" : ""}
                  {m.has_open_invite ? " · invite link sent" : ""}
                </span>
              </span>
              <span className="flex flex-wrap gap-2">
                {(group.is_owner || m.status === "you") && (
                  <button type="button" className={linkButton} onClick={() => setRenaming(renaming === m.id ? null : m.id)}>
                    Rename {m.status === "you" ? "yourself" : m.display_name}
                  </button>
                )}
                {group.is_owner && (m.status === "guest" || m.status === "left") && (
                  <>
                    <button type="button" className={linkButton} disabled={pending} onClick={() => invite(m)}>
                      {m.has_open_invite ? `Make a new link for ${m.display_name}` : `Invite ${m.display_name}`}
                    </button>
                    {m.has_open_invite && (
                      <button type="button" className={linkButton} disabled={pending} onClick={() => run(() => revokeInvite(group.id, m.id), `${m.display_name}'s link no longer works.`)}>
                        Stop {m.display_name}&apos;s link
                      </button>
                    )}
                    <button type="button" className={linkButton} disabled={pending} onClick={() => run(() => deleteGuest(group.id, m.id), `Took ${m.display_name} out of the group.`)}>
                      Take {m.display_name} out
                    </button>
                  </>
                )}
                {group.is_owner && m.status === "joined" && (
                  <>
                    <button
                      type="button"
                      className={linkButton}
                      disabled={pending}
                      onClick={() =>
                        run(
                          () => updateMember(group.id, m.id, { role: m.role === "owner" ? "member" : "owner" }),
                          m.role === "owner" ? `${m.display_name} is no longer an owner.` : `${m.display_name} is now an owner.`,
                        )
                      }
                    >
                      {m.role === "owner" ? `Stop ${m.display_name} being an owner` : `Make ${m.display_name} an owner`}
                    </button>
                    <button type="button" className={linkButton} disabled={pending} onClick={() => run(() => removeMember(group.id, m.id), `Removed ${m.display_name}. What they added stays.`)}>
                      Remove {m.display_name}
                    </button>
                  </>
                )}
              </span>
            </div>
            {renaming === m.id && (
              <form
                className="flex flex-wrap items-end gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  const name = String(new FormData(e.currentTarget).get("name") ?? "").trim();
                  setRenaming(null);
                  run(() => updateMember(group.id, m.id, { display_name: name }), `Renamed to ${name}.`);
                }}
              >
                <label className="flex flex-col gap-1">
                  <span className="text-sm font-bold">New name</span>
                  <input name="name" defaultValue={m.display_name} required maxLength={60} className={field} />
                </label>
                <button type="submit" className="rounded-md border-2 border-current px-3 py-2 text-sm font-bold">Save the name</button>
              </form>
            )}
            {link?.memberId === m.id && <InviteLink url={link.url} name={m.display_name} groupName={group.name} />}
          </li>
        ))}
      </ul>
      {group.is_owner && (
        <form onSubmit={onAdd} className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1">
            <span className="font-bold">Add someone by name</span>
            <input name="name" required maxLength={60} placeholder="Priya" className={field} />
          </label>
          <button type="submit" disabled={pending} className="rounded-md border-2 border-current px-4 py-2 font-bold disabled:opacity-60">
            Add this person
          </button>
        </form>
      )}
      <p role="status" aria-live="polite" className="min-h-6 text-sm" data-testid="members-message">{message}</p>
    </section>
  );
}

function InviteLink({ url, name, groupName }: { url: string; name: string; groupName: string }) {
  const [copied, setCopied] = useState(false);
  const canShare = typeof navigator !== "undefined" && typeof navigator.share === "function";
  return (
    <div className="flex flex-col gap-2 rounded-md border-2 border-current p-3">
      <label className="flex flex-col gap-1">
        <span className="text-sm font-bold">Invite link for {name}</span>
        <input readOnly value={url} onFocus={(e) => e.currentTarget.select()} className={`${field} font-mono text-sm`} data-testid="invite-link" />
      </label>
      <p className="text-sm">Works once, for 7 days. You won&apos;t see this link again, so send it now.</p>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="rounded-md bg-sign-yellow px-3 py-2 text-sm font-bold text-asphalt"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(url);
              setCopied(true);
            } catch {
              setCopied(false);
            }
          }}
        >
          {copied ? "Copied" : "Copy the link"}
        </button>
        {canShare && (
          <button
            type="button"
            className="rounded-md border-2 border-current px-3 py-2 text-sm font-bold"
            onClick={() => void navigator.share({ title: groupName, text: `Join ${groupName} to share costs`, url }).catch(() => undefined)}
          >
            Share the link
          </button>
        )}
      </div>
    </div>
  );
}
