"""One Coach answer, streamed (SPEC §3 "How the Coach works", §7.5; DECISIONS D-023).

A small tool loop over our own OpenRouter client (so the zero-retention provider block, cost
logging and caps stay in one place). Per message: at most 8 tool calls, 1 retry after the Skeptic
rejects a number, 60 seconds. Text streams a sentence at a time, and each sentence is checked by the
Skeptic's code before it is shown: an amount that no tool, memory or message gave is never
displayed. If one slips into a sentence, the partial answer is cleared ("reset") and the model is
asked once to answer again using only its numbers; a sentence that still fails is left out.

Events (server-sent): token {text}, card {card}, reset {}, done {}, error {message}.
"""

import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text

from core.auth import Claims
from core.config import get_settings
from core.db import user_session
from core.llm import OpenRouter, StreamEvent, ToolCall, Usage, stream_chat
from core.prompts import load_prompt
from pipelines.coach import memory, tools
from pipelines.coach.skeptic import Grounding, split_sentences

log = logging.getLogger("coach")

MAX_TOOL_CALLS = 8
DEADLINE_SECONDS = 60.0
HISTORY = 12
CHAT_MONTHLY_ALLOWANCE = 40


class Llm(Protocol):
    def stream(
        self, messages: list[dict[str, Any]], specs: list[dict[str, Any]]
    ) -> Iterator[StreamEvent]: ...


class OpenRouterLlm:
    def __init__(self, client: OpenRouter) -> None:
        self._client = client

    def stream(
        self, messages: list[dict[str, Any]], specs: list[dict[str, Any]]
    ) -> Iterator[StreamEvent]:
        events: Iterator[StreamEvent] = iter(stream_chat(self._client, "coach", messages, specs))
        return events


@dataclass
class Answer:
    shown: list[str] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    usages: list[tuple[Usage, bool]] = field(default_factory=list)
    left_out: bool = False


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class CoachRefused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def check_allowance(claims: Claims) -> None:
    s = get_settings()
    with user_session(claims) as db:
        used = db.execute(
            text(
                "select count(*) from public.chat_messages where role = 'user'"
                " and created_at >= date_trunc('month', now() at time zone 'utc')"
                " at time zone 'utc'"
            )
        ).scalar_one()
        if used >= CHAT_MONTHLY_ALLOWANCE:
            raise CoachRefused(
                429,
                f"That's this month's {CHAT_MONTHLY_ALLOWANCE} Coach messages. "
                "The rest of the app still works.",
            )
        if (
            db.execute(text("select public.llm_spend_this_month()")).scalar_one()
            >= s.llm_monthly_cap_micro_usd
        ):
            raise CoachRefused(
                503,
                "The Coach is paused for everyone until next month. "
                "The rest of the app still works.",
            )


def _context(claims: Claims, user_text: str) -> tuple[list[dict[str, Any]], str | None, list[str]]:
    with user_session(claims) as db:
        profile: Any = (
            db.execute(text("select home_currency, time_zone from public.profiles"))
            .mappings()
            .first()
            or {}
        )
        memories = memory.listing(db)
        past = db.execute(
            text(
                "select role, content from public.chat_messages"
                " order by created_at desc, id desc limit :n"
            ),
            {"n": HISTORY},
        ).all()
        db.execute(
            text("insert into public.chat_messages (role, content) values ('user', :c)"),
            {"c": user_text},
        )
    from services.runway import _zone

    today = datetime.now(_zone(profile.get("time_zone"))).date().isoformat()
    currency = profile.get("home_currency")
    remembered = "\n".join(f"- {m['key']}: {m['value']}" for m in memories) or "(nothing yet)"
    system = (
        load_prompt("coach")
        .replace("{today}", today)
        .replace("{currency}", currency or "not chosen yet")
        .replace("{memories}", remembered)
    )
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages += [{"role": r.role, "content": r.content} for r in reversed(past)]
    messages.append({"role": "user", "content": user_text})
    known = (
        [m["value"] for m in memories] + [r.content for r in past if r.role == "user"] + [user_text]
    )
    return messages, currency, known


def answer(claims: Claims, user_text: str, llm: Llm) -> Iterator[str]:
    """Server-sent events for one answer. Never raises: failures end with an error event."""
    started = time.monotonic()
    result = Answer()
    try:
        messages, currency, known = _context(claims, user_text)
        grounding = Grounding(currency)
        grounding.add_text(known)
        tool_calls = 0
        retried = False
        while True:
            if time.monotonic() - started > DEADLINE_SECONDS:
                yield sse("error", {"message": "That took too long. Try asking again."})
                break
            pending = ""
            draft: list[str] = []
            rejected: list[tuple[int, str]] = []
            final: StreamEvent | None = None
            for event in llm.stream(messages, tools.SPECS if tool_calls < MAX_TOOL_CALLS else []):
                if event.done:
                    final = event
                    break
                pending += event.text
                sentences, pending = split_sentences(pending)
                for sentence in sentences:
                    bad = grounding.ungrounded(sentence)
                    if bad and not retried:
                        rejected = bad
                        break
                    if bad:
                        result.left_out = True
                        continue
                    draft.append(sentence)
                    result.shown.append(sentence)
                    yield sse("token", {"text": sentence})
                if rejected:
                    break
            if final is not None and final.usage is not None:
                result.usages.append((final.usage, final.error is None))
            if rejected:  # one retry, from a clean slate
                retried = True
                result.shown.clear()
                yield sse("reset", {})
                shown = ", ".join(f"{m / 100:.2f} {c}" for m, c in rejected[:3])
                messages.append({"role": "assistant", "content": "".join(draft)})
                messages.append(
                    {
                        "role": "user",
                        "content": "(Checker: these amounts aren't in any tool result, memory or "
                        f"message: {shown}. Answer again using only amounts from your tools; "
                        "call what_if for the effect of a purchase. Don't mention this note.)",
                    }
                )
                continue
            if final is None or final.error:
                yield sse(
                    "error",
                    {"message": "The Coach couldn't answer just now. Try again in a minute."},
                )
                break
            if final.tool_calls and tool_calls >= MAX_TOOL_CALLS:
                yield sse(
                    "error", {"message": "That needed too many steps. Try a simpler question."}
                )
                break
            if final.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(draft) or None,
                        "tool_calls": [
                            {
                                "id": c.id,
                                "type": "function",
                                "function": {"name": c.name, "arguments": c.arguments},
                            }
                            for c in final.tool_calls
                        ],
                    }
                )
                for call in final.tool_calls[: max(0, MAX_TOOL_CALLS - tool_calls)]:
                    tool_calls += 1
                    yield from _run_tool(
                        claims, call, user_text, currency, grounding, result, messages
                    )
                for call in final.tool_calls[max(0, MAX_TOOL_CALLS - tool_calls) :]:
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": '{"error": "too many tool calls"}',
                        }
                    )
                continue
            # The end of the answer: whatever is left in the buffer goes through the same check.
            if pending.strip():
                if grounding.ungrounded(pending):
                    result.left_out = True
                else:
                    result.shown.append(pending)
                    yield sse("token", {"text": pending})
            if result.left_out:
                note = " (I left out a number I couldn't check against your data.)"
                result.shown.append(note)
                yield sse("token", {"text": note})
            yield sse("done", {})
            break
    except CoachRefused as refused:
        yield sse("error", {"message": refused.message})
    except Exception:
        yield sse(
            "error", {"message": "The Coach couldn't answer just now. Try again in a minute."}
        )
    finally:
        _save(claims, result)


def _run_tool(
    claims: Claims,
    call: ToolCall,
    user_text: str,
    currency: str | None,
    grounding: Grounding,
    result: Answer,
    messages: list[dict[str, Any]],
) -> Iterator[str]:
    with user_session(claims) as db:
        turn = tools.Turn(db=db, now=tools.now_utc(), currency=currency, user_text=user_text)
        output = tools.call(turn, call.name, call.arguments)
    grounding.add_result(output)
    for card in turn.cards:
        if card.get("type") in tools.CARD_TYPES and card not in result.cards:
            result.cards.append(card)
            yield sse("card", {"card": card})
    messages.append(
        {
            "role": "tool",
            "tool_call_id": call.id,
            "content": json.dumps(output, default=str)[:12000],
        }
    )


def _save(claims: Claims, result: Answer) -> None:
    try:
        with user_session(claims) as db:
            for usage, ok in result.usages:
                db.execute(
                    text(
                        "insert into public.llm_usage (role, model, provider, input_tokens,"
                        " output_tokens, cost_micro_usd, ok)"
                        " values ('coach', :m, :p, :i, :o, :c, :ok)"
                    ),
                    {
                        "m": usage.model,
                        "p": usage.provider,
                        "i": min(usage.input_tokens, 10_000_000),
                        "o": min(usage.output_tokens, 10_000_000),
                        "c": min(usage.cost_micro_usd, 1_000_000),
                        "ok": ok,
                    },
                )
            content = "".join(result.shown).strip()
            if content or result.cards:
                db.execute(
                    text(
                        "insert into public.chat_messages (role, content, cards)"
                        " values ('assistant', :c, cast(:k as jsonb))"
                    ),
                    {"c": content[:8000], "k": json.dumps(result.cards)},
                )
    except Exception as exc:  # never log the content; a lost history line isn't a failed answer
        log.warning("coach save failed: %s", type(exc).__name__)


def role_model() -> str | None:
    from core.llm import role_config

    return role_config("coach").model
