"""The Coach: chat, history and memory (SPEC §3, §7.5; DECISIONS D-023)."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from core.auth import Claims, current_user
from core.config import get_settings
from core.db import UserDb
from core.llm import OpenRouter
from pipelines.coach import agent, memory, tools
from pipelines.coach.fake import FakeLlm
from routes.entries import SafeText

router = APIRouter(tags=["coach"])


def get_llm() -> agent.Llm | None:
    """The model (strict key first, D-012), or the fake Coach on a local database with
    READER_MODE=fake or no key at all. None hosted with no key: the Coach says it isn't set up."""
    s = get_settings()
    if s.reader_mode == "fake" and s.database_is_local:
        return FakeLlm()
    key = s.openrouter_api_key_strict or s.openrouter_api_key
    if key:
        return agent.OpenRouterLlm(OpenRouter(key))
    return FakeLlm() if s.database_is_local else None


class Ask(BaseModel):
    text: SafeText = Field(min_length=1, max_length=2000)


@router.post("/coach/messages")
def ask(body: Ask, claims: Annotated[Claims, Depends(current_user)]) -> StreamingResponse:
    llm = get_llm()
    if llm is None:
        raise HTTPException(503, "The Coach isn't set up on this server yet.")
    try:
        agent.check_allowance(claims)
    except agent.CoachRefused as refused:
        raise HTTPException(refused.status, refused.message) from None
    return StreamingResponse(
        agent.answer(claims, body.text, llm),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/coach/messages")
def history(db: UserDb) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "select id, role, content, cards, created_at from public.chat_messages"
            " order by created_at desc, id desc limit 50"
        )
    ).mappings()
    return [
        {
            "id": str(r["id"]),
            "role": r["role"],
            "content": r["content"],
            "cards": r["cards"],
            "created_at": r["created_at"].isoformat(),
        }
        for r in reversed(list(rows))
    ]


@router.delete("/coach/messages", status_code=status.HTTP_204_NO_CONTENT)
def clear_history(db: UserDb) -> None:
    db.execute(text("delete from public.chat_messages"))


@router.get("/coach/spending")
def spending_card(db: UserDb, days: int = 30) -> dict[str, Any]:
    """The SpendingCard's own numbers (the Coach only says which card, never the figures)."""
    if not 1 <= days <= 90:
        raise HTTPException(422, "Pick 1 to 90 days.")
    turn = tools.Turn(db=db, now=tools.now_utc(), currency=None, user_text="")
    return tools.get_spending(turn, {"days": days})


# ---- Memory page (SPEC §7.5: see, edit and delete everything remembered) ---------------------


@router.get("/memories")
def list_memories(db: UserDb) -> list[dict[str, str]]:
    return memory.listing(db)


class NewMemory(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=300)


class MemoryChange(BaseModel):
    value: str = Field(min_length=1, max_length=300)


def _checked(key: str, value: str) -> tuple[str, str]:
    try:
        # What the person types here is theirs to keep, amounts included (they said it).
        return memory.check(key, value, value)
    except memory.MemoryRefused as refused:
        raise HTTPException(422, str(refused).capitalize() + ".") from None


@router.post("/memories", status_code=status.HTTP_201_CREATED)
def add_memory(body: NewMemory, db: UserDb) -> dict[str, str]:
    key, value = _checked(body.key, body.value)
    try:
        memory.save(db, key, value)
    except memory.MemoryRefused as refused:
        raise HTTPException(409, str(refused).capitalize() + ".") from None
    return {"key": key}


@router.patch("/memories/{memory_id}")
def change_memory(memory_id: UUID, body: MemoryChange, db: UserDb) -> dict[str, str]:
    key = db.execute(
        text("select key from public.memories where id = :i"), {"i": memory_id}
    ).scalar_one_or_none()
    if key is None:
        raise HTTPException(404, "Not found.")
    _, value = _checked(key, body.value)
    db.execute(
        text("update public.memories set value = :v, updated_at = now() where id = :i"),
        {"v": value, "i": memory_id},
    )
    return {"key": key}


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(memory_id: UUID, db: UserDb) -> None:
    gone = db.execute(
        text("delete from public.memories where id = :i returning id"), {"i": memory_id}
    ).first()
    if gone is None:
        raise HTTPException(404, "Not found.")
