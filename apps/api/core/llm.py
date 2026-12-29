"""Model calls through OpenRouter (SPEC §4 Models and cost guard).

- `config/models.yaml` maps a role to a model, so swapping one is a one-line change.
- Every request sends the provider block from that file: zero-data-retention routing, no data
  collection, and `require_parameters` so an endpoint that would ignore the JSON schema is never
  used. A role can add to it (the reader is pinned to the endpoints DECISIONS D-012 accepted).
- Every call returns its token counts and cost, which the caller stores in `llm_usage`.
- Nothing here logs a prompt, an image or a reply (SPEC §9). Errors carry fixed codes only.
"""

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, Field

from core.config import API_DIR

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# A successful reply that doesn't say what it cost is counted at this (about 10x a normal read),
# so a missing figure can never make reads free or slip past the allowance and the cap.
UNKNOWN_COST_MICRO_USD = 10_000
ErrorCode = Literal["reader_unavailable", "reader_failed", "reader_timeout", "unreadable_reply"]


class RoleConfig(BaseModel):
    model: str | None
    max_tokens: int = Field(default=2000, gt=0)
    temperature: float | None = None
    reasoning: dict[str, Any] | None = None
    provider: dict[str, Any] = Field(default_factory=dict)


@lru_cache
def role_config(role: str) -> RoleConfig:
    raw = yaml.safe_load((API_DIR / "config" / "models.yaml").read_text(encoding="utf-8"))
    entry = dict(raw["roles"][role])
    provider = {**raw.get("provider", {}), **(entry.pop("provider", None) or {})}
    return RoleConfig(**entry, provider=provider)


@dataclass(frozen=True)
class Usage:
    model: str
    provider: str | None
    input_tokens: int
    output_tokens: int
    cost_micro_usd: int


@dataclass(frozen=True)
class Reply:
    content: str | None
    usage: Usage | None  # present whenever the provider reported one, even if the reply is bad
    error: ErrorCode | None


def cost_to_micro_usd(cost: object) -> int | None:
    """OpenRouter's `usage.cost` (USD credits, a JSON number) as whole micro-dollars, half-even.
    Parsed from its text so binary floating point never touches the amount."""
    if isinstance(cost, bool) or not isinstance(cost, (int, float, str)):
        return None
    try:
        value = Decimal(str(cost))
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0:
        return None
    return int((value * 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _usage(model: str, body: dict[str, Any]) -> Usage | None:
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return None
    cost = cost_to_micro_usd(usage.get("cost"))
    if cost is None:
        return None
    provider = body.get("provider")
    return Usage(
        model=str(body.get("model") or model)[:100],
        provider=provider[:100] if isinstance(provider, str) else None,
        input_tokens=max(0, int(usage.get("prompt_tokens") or 0)),
        output_tokens=max(0, int(usage.get("completion_tokens") or 0)),
        cost_micro_usd=cost,
    )


class OpenRouter:
    def __init__(self, api_key: str, http: httpx.Client | None = None) -> None:
        self._key = api_key
        self._http = http or httpx.Client()

    def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        timeout: float = 45.0,
        model: str | None = None,
    ) -> Reply:
        """`model` overrides the role's model (the evaluation compares candidates with it)."""
        cfg = role_config(role)
        chosen = model or cfg.model
        if not self._key or not chosen:
            return Reply(content=None, usage=None, error="reader_unavailable")
        request: dict[str, Any] = {
            "model": chosen,
            "messages": messages,
            "max_tokens": cfg.max_tokens,
            "provider": cfg.provider,
        }
        if cfg.temperature is not None:
            request["temperature"] = cfg.temperature
        if cfg.reasoning is not None:
            request["reasoning"] = cfg.reasoning
        if schema is not None:
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": f"{role}_result", "strict": True, "schema": schema},
            }
        try:
            response = self._http.post(
                OPENROUTER_URL,
                headers={"Authorization": f"Bearer {self._key}"},
                json=request,
                timeout=timeout,
            )
        except httpx.TimeoutException:
            # The provider may still have done (and billed) the work: count it, so timeouts can't
            # make reads free or slip past the allowance and the cap.
            billed = Usage(chosen, None, 0, 0, UNKNOWN_COST_MICRO_USD)
            return Reply(content=None, usage=billed, error="reader_timeout")
        except httpx.HTTPError:
            return Reply(content=None, usage=None, error="reader_failed")
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError):
            return Reply(content=None, usage=None, error="reader_failed")
        if not isinstance(body, dict):
            return Reply(content=None, usage=None, error="reader_failed")
        usage = _usage(chosen, body)
        if usage is None and response.status_code == 200:
            usage = Usage(chosen, None, 0, 0, UNKNOWN_COST_MICRO_USD)
        if response.status_code != 200 or "error" in body:
            return Reply(content=None, usage=usage, error="reader_failed")
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            return Reply(content=None, usage=usage, error="unreadable_reply")
        if not isinstance(content, str) or not content.strip():
            return Reply(content=None, usage=usage, error="unreadable_reply")
        return Reply(content=content, usage=usage, error=None)


# ---- Streaming with tools (the Coach, SPEC §3, §7.5; DECISIONS D-023) -------------------------


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, parsed (and checked) by the caller


@dataclass(frozen=True)
class StreamEvent:
    """`text`: a piece of the answer. The last event has `done` set, with any tool calls the model
    asked for, the usage, and an error code if the call failed."""

    text: str = ""
    done: bool = False
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None
    error: ErrorCode | None = None


def stream_chat(
    client: "OpenRouter",
    role: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    timeout: float = 30.0,
) -> Any:
    """Yields StreamEvents. Same provider block, cost accounting and error codes as `chat`."""
    cfg = role_config(role)
    if not client._key or not cfg.model:
        yield StreamEvent(done=True, error="reader_unavailable")
        return
    request: dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
        "max_tokens": cfg.max_tokens,
        "provider": cfg.provider,
        "stream": True,
        "usage": {"include": True},
    }
    if tools:
        request["tools"] = tools
    if cfg.temperature is not None:
        request["temperature"] = cfg.temperature
    if cfg.reasoning is not None:
        request["reasoning"] = cfg.reasoning
    calls: dict[int, dict[str, str]] = {}
    usage: Usage | None = None
    try:
        with client._http.stream(
            "POST",
            OPENROUTER_URL,
            headers={"Authorization": f"Bearer {client._key}"},
            json=request,
            timeout=timeout,
        ) as response:
            if response.status_code != 200:
                yield StreamEvent(done=True, error="reader_failed")
                return
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue  # keep-alive comments
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if "error" in chunk:
                    yield StreamEvent(done=True, usage=usage, error="reader_failed")
                    return
                usage = _usage(cfg.model, chunk) or usage
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        yield StreamEvent(text=piece)
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(
                            int(tc.get("index", 0)), {"id": "", "name": "", "args": ""}
                        )
                        slot["id"] = tc.get("id") or slot["id"]
                        fn = tc.get("function") or {}
                        slot["name"] += fn.get("name") or ""
                        slot["args"] += fn.get("arguments") or ""
    except httpx.TimeoutException:
        yield StreamEvent(
            done=True,
            usage=usage or Usage(cfg.model, None, 0, 0, UNKNOWN_COST_MICRO_USD),
            error="reader_timeout",
        )
        return
    except httpx.HTTPError:
        yield StreamEvent(done=True, usage=usage, error="reader_failed")
        return
    if usage is None:
        usage = Usage(cfg.model, None, 0, 0, UNKNOWN_COST_MICRO_USD)
    found = tuple(
        ToolCall(c["id"] or f"call_{i}", c["name"], c["args"] or "{}")
        for i, c in sorted(calls.items())
        if c["name"]
    )
    yield StreamEvent(done=True, tool_calls=found, usage=usage)
