import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from questlog.database import get_db
from questlog.routers.events import SSE_HEADERS
from questlog.services import habits
from questlog.services.income import local_today

router = APIRouter(prefix="/habits", tags=["habits"])

MAX_TURNS = 20


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20000)


class AskIn(BaseModel):
    start: dt.date
    end: dt.date
    messages: list[ChatTurn] = Field(min_length=1, max_length=MAX_TURNS)


def _check_range(start: dt.date, end: dt.date) -> None:
    if end < start or (end - start).days >= habits.MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"Pick a range of at most {habits.MAX_RANGE_DAYS} days")


@router.get("/report")
def report(start: dt.date, end: dt.date, db: Session = Depends(get_db)):
    """Daily work stats and the sessions behind them, plus whether the AI panel is set up."""
    _check_range(start, end)
    return {**habits.habits_report(db, start, end), "ai_configured": habits.ai_configured(), "model": habits.MODEL}


@router.post("/ask")
def ask(payload: AskIn, db: Session = Depends(get_db)):
    """Stream Claude's answer (Markdown text) about work habits in the range."""
    _check_range(payload.start, payload.end)
    if not habits.ai_configured():
        raise HTTPException(status_code=503, detail="Set ANTHROPIC_API_KEY in the server's .env and restart to use the AI panel")
    if payload.messages[-1].role != "user":
        raise HTTPException(status_code=400, detail="The last message must be a question")
    data = habits.habits_report(db, payload.start, payload.end)
    if not data["sessions"]:
        raise HTTPException(status_code=400, detail="No work sessions in this range yet. Sync, or pick another range.")
    messages = [m.model_dump() for m in payload.messages]
    return StreamingResponse(habits.ask(data, messages, local_today()), media_type="text/plain; charset=utf-8", headers=SSE_HEADERS)
