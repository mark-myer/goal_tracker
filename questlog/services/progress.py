from sqlalchemy.orm import Session

from questlog.database import Metric, MetricHistory, Quest, User, utcnow

# XP needed to reach each level; beyond the last entry each level doubles.
LEVEL_THRESHOLDS = [0, 100, 250, 500, 1000, 2000, 4000, 8000]
QUEST_STATUSES = ("active", "completed", "abandoned")


def metric_progress(metric: Metric) -> float:
    if metric.target_value <= 0:
        return 0.0
    return max(0.0, min(100.0, (metric.current_value / metric.target_value) * 100))


def quest_progress(quest: Quest) -> float:
    if not quest.metrics:
        return 0.0
    return sum(metric_progress(metric) for metric in quest.metrics) / len(quest.metrics)


def level_threshold(level: int) -> int:
    if level < len(LEVEL_THRESHOLDS):
        return LEVEL_THRESHOLDS[level]
    return LEVEL_THRESHOLDS[-1] * 2 ** (level - len(LEVEL_THRESHOLDS) + 1)


def level_info(total_xp: int) -> tuple[int, int, int]:
    """Return (level, xp at start of this level, xp needed for the next level)."""
    level = 0
    while total_xp >= level_threshold(level + 1):
        level += 1
    return level, level_threshold(level), level_threshold(level + 1)


def derive_level(total_xp: int) -> int:
    return level_info(total_xp)[0]


def ensure_user(db: Session) -> User:
    user = db.query(User).first()
    if not user:
        user = User(username="adventurer", total_xp=0, level=0)
        db.add(user)
        db.flush()
    return user


def _grant(user: User, amount: int) -> None:
    user.total_xp = max(0, user.total_xp + amount)
    user.level = derive_level(user.total_xp)


def set_quest_status(db: Session, quest: Quest, status: str) -> bool:
    """Change a quest's status, granting or revoking XP. Returns True if it just completed.

    XP is granted on entering "completed" and taken back on leaving it, so a
    quest can't be completed repeatedly to farm XP.
    """
    if status not in QUEST_STATUSES:
        raise ValueError(f"Unknown quest status '{status}'")
    if status == quest.status:
        return False

    user = ensure_user(db)
    if quest.status == "completed":
        _grant(user, -quest.xp_awarded)
        quest.xp_awarded = 0
        quest.completed_at = None

    quest.status = status
    if status == "completed":
        quest.completed_at = utcnow()
        quest.xp_awarded = quest.xp_reward
        _grant(user, quest.xp_reward)
        return True
    return False


def sync_xp_reward(db: Session, quest: Quest) -> None:
    """If a completed quest's reward was edited, adjust the XP already granted."""
    if quest.status == "completed" and quest.xp_awarded != quest.xp_reward:
        _grant(ensure_user(db), quest.xp_reward - quest.xp_awarded)
        quest.xp_awarded = quest.xp_reward


def sync_quest_completion(db: Session, quest: Quest) -> tuple[float, bool]:
    """Complete or reopen an active/completed quest to match its metrics.

    Abandoned quests are left alone. Returns (progress, completed_now).
    """
    progress = quest_progress(quest)
    if quest.status == "active" and progress >= 100:
        return progress, set_quest_status(db, quest, "completed")
    if quest.status == "completed" and quest.metrics and progress < 100:
        set_quest_status(db, quest, "active")
    return progress, False


def apply_metric_update(db: Session, metric: Metric, raw_value: float, transformed_value: float) -> tuple[float, bool]:
    metric.current_value = transformed_value
    metric.last_polled_at = utcnow()
    db.add(MetricHistory(metric_id=metric.id, raw_value=raw_value, value=transformed_value))
    return sync_quest_completion(db, metric.quest)
