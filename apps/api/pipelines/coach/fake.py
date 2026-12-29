"""A stand-in Coach for local runs and tests (no model, no spending; like the fake reader).

It picks one tool by keyword, then answers with the numbers that tool returned, through the same
loop, Skeptic and cards as the real one.
"""

import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from core.llm import StreamEvent, ToolCall
from pipelines.night_watch.text import money


def _pick(question: str) -> tuple[str, dict[str, Any]]:
    q = question.lower()
    m = re.search(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)", question)
    if m and re.search(r"afford|buy|spend \$|what if|flight|trip", q):
        return "what_if", {
            "amount": m.group(1).replace(",", ""),
            "date": (date.today() + timedelta(days=7)).isoformat(),
        }
    if "remember" in q:
        return "remember", {
            "key": "note",
            "value": re.split(r"(?i)remember", question, maxsplit=1)[-1].strip(" :,.") or "noted",
        }
    if re.search(r"spen[dt]|spending", q):
        return "get_spending", {"days": 30}
    if "bill" in q:
        return "list_bills", {}
    if re.search(r"split|owe|group", q):
        return "get_splits", {}
    return "get_runway", {}


def _say(name: str, result: dict[str, Any]) -> str:
    if "error" in result:
        return "I couldn't look that up just now."
    cur = result.get("currency")
    if name == "get_runway" and cur:
        low = result["low"]
        return (
            f"Your money looks {result['status'].title()}. "
            f"The lowest point is about {money(low['amount_minor'], cur)} on {low['date']}."
        )
    if name == "what_if" and cur:
        after = result["after"]
        return (
            f"After that {money(result['purchase_minor'], cur)} purchase you'd be "
            f"{after['status'].title()}, lowest about {money(after['low']['amount_minor'], cur)}."
        )
    if name == "get_spending":
        totals = result.get("totals") or []
        if not totals:
            return f"I don't see any spending in the last {result['days']} days."
        t = totals[0]
        return (
            f"You spent {money(t['spent_minor'], t['currency'])} in the last {result['days']} days."
        )
    if name == "list_bills":
        n = len(result.get("bills", []))
        return (
            f"You have {n} bill{'s' if n != 1 else ''} coming up."
            if n
            else "You haven't added any bills yet."
        )
    if name == "get_splits":
        n = len(result.get("groups", []))
        return (
            f"You're in {n} shared group{'s' if n != 1 else ''}."
            if n
            else "You're not in any shared groups yet."
        )
    if name == "remember":
        return "Got it, I'll remember that."
    return "Here's what I found."


class FakeLlm:
    def stream(
        self, messages: list[dict[str, Any]], specs: list[dict[str, Any]]
    ) -> Iterator[StreamEvent]:
        last = messages[-1]
        if last["role"] == "tool":
            call = next(
                m for m in reversed(messages) if m["role"] == "assistant" and m.get("tool_calls")
            )
            name = call["tool_calls"][0]["function"]["name"]
            reply = _say(name, json.loads(last["content"]))
            for word in reply.split(" "):
                yield StreamEvent(text=word + " ")
            yield StreamEvent(done=True)
            return
        question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        name, args = _pick(question)
        yield StreamEvent(done=True, tool_calls=(ToolCall("call_0", name, json.dumps(args)),))
