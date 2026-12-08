import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from questlog.database import StreakDay, StreakGoal, get_db
from questlog.routers.events import broadcast_event
from questlog.services import streak_goals
from questlog.services.income import local_today

router = APIRouter(prefix="/streaks", tags=["streaks"])


class StreakGoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    icon: str | None = Field(default=None, max_length=16)
    target: float = Field(default=1, gt=0, le=100000)
    unit: str | None = Field(default=None, max_length=30)
    period: Literal["day", "week"] = "day"
    start_date: dt.date | None = None
    rest_days: list[int] = Field(default_factory=list)  # weekdays, Mon=0; daily goals only
    freezes: bool = True
    active: bool = True
    sort_order: int = 0

    @field_validator("rest_days")
    @classmethod
    def _check_rest_days(cls, value: list[int]) -> list[int]:
        days = sorted(set(value))
        if any(d < 0 or d > 6 for d in days):
            raise ValueError("rest_days are weekdays 0 (Mon) to 6 (Sun)")
        if len(days) > 6:
            raise ValueError("Leave at least one day a week that isn't a rest day")
        return days


class LogIn(BaseModel):
    amount: float = Field(default=1, ge=-100000, le=100000)
    day: dt.date | None = None  # defaults to today (local)


class SetDayIn(BaseModel):
    amount: float = Field(ge=0, le=100000)


def _goal_or_404(db: Session, goal_id: int) -> StreakGoal:
    goal = db.get(StreakGoal, goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="Streak not found")
    return goal


def _check_day(day: dt.date, today: dt.date) -> None:
    if day > today:
        raise HTTPException(status_code=400, detail="Can't log a day in the future")


def _changed(db: Session, goal: StreakGoal, celebration: streak_goals.Celebration | None, today: dt.date) -> dict:
    db.commit()
    summary = streak_goals.summarize(db, goal, today)
    broadcast_event({"goal_id": goal.id}, event="streak_update")
    if celebration is None:
        return summary
    return {**summary, "celebrate": {
        "period_hit": celebration.period_hit,
        "milestone": celebration.milestone,
        "freeze_earned": celebration.freeze_earned,
    }}


@router.get("/goals")
def list_goals(db: Session = Depends(get_db)):
    today = local_today()
    goals = db.query(StreakGoal).order_by(StreakGoal.active.desc(), StreakGoal.sort_order, StreakGoal.id).all()
    return [streak_goals.summarize(db, g, today) for g in goals]


@router.post("/goals", status_code=201)
def create_goal(payload: StreakGoalIn, db: Session = Depends(get_db)):
    today = local_today()
    goal = StreakGoal(**payload.model_dump(exclude={"start_date"}), start_date=payload.start_date or today)
    db.add(goal)
    db.flush()
    return _changed(db, goal, None, today)


@router.get("/goals/{goal_id}")
def get_goal(goal_id: int, db: Session = Depends(get_db)):
    return streak_goals.summarize(db, _goal_or_404(db, goal_id))


@router.put("/goals/{goal_id}")
def update_goal(goal_id: int, payload: StreakGoalIn, db: Session = Depends(get_db)):
    goal = _goal_or_404(db, goal_id)
    for field, value in payload.model_dump(exclude={"start_date"}).items():
        setattr(goal, field, value)
    if payload.start_date:
        goal.start_date = payload.start_date
    return _changed(db, goal, None, local_today())


@router.delete("/goals/{goal_id}", status_code=204)
def delete_goal(goal_id: int, db: Session = Depends(get_db)):
    db.delete(_goal_or_404(db, goal_id))
    db.commit()
    broadcast_event({"goal_id": goal_id}, event="streak_update")


@router.post("/goals/{goal_id}/log")
def log(goal_id: int, payload: LogIn, db: Session = Depends(get_db)):
    """Add to a day's total (negative to undo). Returns the summary plus what to celebrate."""
    goal = _goal_or_404(db, goal_id)
    today = local_today()
    day = payload.day or today
    _check_day(day, today)
    row = db.query(StreakDay).filter(StreakDay.goal_id == goal.id, StreakDay.day == day).first()
    current = row.amount if row else 0.0
    celebration = streak_goals.set_day(db, goal, day, current + payload.amount, today)
    return _changed(db, goal, celebration, today)


@router.put("/goals/{goal_id}/days/{day}")
def set_day(goal_id: int, day: dt.date, payload: SetDayIn, db: Session = Depends(get_db)):
    """Set a day's total outright (backfill or correct a past day)."""
    goal = _goal_or_404(db, goal_id)
    today = local_today()
    _check_day(day, today)
    celebration = streak_goals.set_day(db, goal, day, payload.amount, today)
    return _changed(db, goal, celebration, today)
