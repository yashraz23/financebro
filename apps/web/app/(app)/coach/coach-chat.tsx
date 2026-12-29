"use client";

import { useRef, useState, useTransition, type FormEvent } from "react";
import type { ChatMessage, CoachCard } from "@/lib/api";
import { runAction } from "@/lib/run-action";
import { clearChat } from "./actions";
import { CardView } from "./cards";

type Shown = { id: string; role: "user" | "assistant"; content: string; cards: CoachCard[]; status?: string };

// Answers are plain text; only links to irs.gov (the Tax Guide's sources) become links.
const LINK = /\[([^\]]{1,200})\]\((https:\/\/www\.irs\.gov\/[^)\s]{1,500})\)/g;

function Linked({ text }: { text: string }) {
  const parts: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(LINK)) {
    parts.push(text.slice(last, m.index));
    parts.push(<a key={m.index} href={m[2]} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">{m[1]}</a>);
    last = (m.index ?? 0) + m[0].length;
  }
  parts.push(text.slice(last));
  return <>{parts}</>;
}

const STARTERS = ["How am I doing this month?", "Can I afford a $400 flight next week?", "What did I spend in the last 30 days?"];

export function CoachChat({ initial }: { initial: ChatMessage[] }) {
  const [messages, setMessages] = useState<Shown[]>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const input = useRef<HTMLTextAreaElement>(null);

  const update = (id: string, fn: (m: Shown) => Shown) => setMessages((all) => all.map((m) => (m.id === id ? fn(m) : m)));

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || busy) return;
    setError(null);
    setBusy(true);
    const replyId = `a-${Date.now()}`;
    setMessages((all) => [...all, { id: `u-${Date.now()}`, role: "user", content: question, cards: [] }, { id: replyId, role: "assistant", content: "", cards: [] }]);
    if (input.current) input.current.value = "";
    try {
      const res = await fetch("/coach/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: question }) });
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => ({ detail: "The Coach couldn't answer just now." }));
        setMessages((all) => all.filter((m) => m.id !== replyId));
        setError(body.detail ?? "The Coach couldn't answer just now.");
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const blocks = buffer.split("\n\n");
        buffer = blocks.pop() ?? "";
        for (const block of blocks) {
          const event = /^event: (.*)$/m.exec(block)?.[1];
          const data = /^data: (.*)$/m.exec(block)?.[1];
          if (!event || data === undefined) continue;
          const payload = JSON.parse(data);
          if (event === "token") update(replyId, (m) => ({ ...m, content: m.content + payload.text, status: undefined }));
          else if (event === "status") update(replyId, (m) => ({ ...m, status: payload.text }));
          else if (event === "reset") update(replyId, (m) => ({ ...m, content: "" }));
          else if (event === "card") update(replyId, (m) => ({ ...m, cards: [...m.cards, payload.card] }));
          else if (event === "error") setError(payload.message);
        }
      }
    } catch {
      setError("Couldn't reach the Coach. Check your connection and try again.");
    } finally {
      setMessages((all) => all.filter((m) => m.id !== replyId || m.content || m.cards.length));
      setBusy(false);
    }
  };

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    void send(input.current?.value ?? "");
  };

  return (
    <div className="flex flex-col gap-4">
      {messages.length === 0 ? (
        <div className="flex flex-col gap-2">
          <p className="text-sm">Ask about your money in plain words. Every number comes from your own data.</p>
          <div className="flex flex-wrap gap-2">
            {STARTERS.map((s) => (
              <button key={s} type="button" className="rounded-md border-2 border-current px-3 py-2 text-sm" disabled={busy} onClick={() => void send(s)}>{s}</button>
            ))}
          </div>
        </div>
      ) : (
        <ol className="flex flex-col gap-3" aria-live="polite" data-testid="coach-messages">
          {messages.map((m) => (
            <li key={m.id} className={`flex flex-col gap-2 ${m.role === "user" ? "items-end" : "items-start"}`}>
              <p className={`max-w-[90%] whitespace-pre-wrap rounded-md px-4 py-2 ${m.role === "user" ? "bg-sign-yellow text-asphalt" : "bg-card"}`}>
                <span className="sr-only">{m.role === "user" ? "You: " : "Coach: "}</span>
                {m.content ? <Linked text={m.content} /> : busy && m.role === "assistant" ? (m.status ?? "Looking at your numbers...") : ""}
              </p>
              {m.cards.map((c, i) => <div key={i} className="w-full max-w-[90%]"><CardView card={c} /></div>)}
            </li>
          ))}
        </ol>
      )}
      {error && <p role="alert" className="text-sm">{error}</p>}
      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <label htmlFor="coach-input" className="text-sm font-bold">Your question</label>
        <textarea id="coach-input" ref={input} rows={2} maxLength={2000} disabled={busy} className="rounded-md border border-current/40 bg-card px-3 py-2 text-base"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(e.currentTarget.value); } }} />
        <div className="flex flex-wrap gap-2">
          <button type="submit" className="rounded-md bg-sign-yellow px-4 py-2 font-bold text-asphalt disabled:opacity-60" disabled={busy}>{busy ? "Answering..." : "Ask the Coach"}</button>
          {messages.length > 0 && (
            <button type="button" className="rounded-md border-2 border-current px-3 py-2 text-sm" disabled={busy || pending}
              onClick={() => start(async () => { const r = await runAction(() => clearChat()); if (r.ok) setMessages([]); else setError(r.error); })}>
              Clear this chat
            </button>
          )}
        </div>
      </form>
      <p className="text-xs">The Coach can&apos;t move money or message anyone. It doesn&apos;t pick investments. For taxes it gives general information only.</p>
    </div>
  );
}
