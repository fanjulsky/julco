from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class ReviewState:
    stability: float = 1.0
    difficulty: float = 5.0
    consecutive_correct: int = 0


@dataclass(frozen=True)
class ReviewResult:
    stability: float
    difficulty: float
    consecutive_correct: int
    interval_days: int
    next_review: str


def schedule_review(
    score: float,
    state: ReviewState | None = None,
    now: datetime | None = None,
) -> ReviewResult:
    """A compact FSRS-inspired scheduler with transparent behavior.

    Score is normalized to 0..1. It is deliberately simpler than the full FSRS
    model, but preserves the useful behavior: failures reset the interval,
    difficult recalls grow slowly, and confident recalls grow faster.
    """
    current = state or ReviewState()
    current_time = now or datetime.now(timezone.utc)
    score = max(0.0, min(1.0, float(score)))

    if score < 0.5:
        stability = max(0.5, current.stability * 0.55)
        difficulty = min(10.0, current.difficulty + 0.8)
        streak = 0
        interval = 1
    elif score < 0.75:
        stability = max(1.0, current.stability * 1.35)
        difficulty = min(10.0, current.difficulty + 0.25)
        streak = current.consecutive_correct + 1
        interval = max(2, round(stability))
    elif score < 0.95:
        stability = current.stability * (1.8 + min(current.consecutive_correct, 4) * 0.08)
        difficulty = max(1.0, current.difficulty - 0.2)
        streak = current.consecutive_correct + 1
        interval = max(3, round(stability))
    else:
        stability = current.stability * (2.35 + min(current.consecutive_correct, 5) * 0.1)
        difficulty = max(1.0, current.difficulty - 0.45)
        streak = current.consecutive_correct + 1
        interval = max(4, round(stability))

    interval = min(interval, 180)
    due = current_time + timedelta(days=interval)
    return ReviewResult(
        stability=round(stability, 3),
        difficulty=round(difficulty, 3),
        consecutive_correct=streak,
        interval_days=interval,
        next_review=due.isoformat(),
    )


def blend_mastery(old_mastery: float, score: float, attempts: int) -> float:
    """Update topic mastery without letting one lucky answer dominate."""
    old = max(0.0, min(1.0, old_mastery))
    score = max(0.0, min(1.0, score))
    weight = 0.42 if attempts < 3 else 0.25
    if score < 0.5:
        weight = max(weight, 0.35)
    return round(max(0.0, min(1.0, old * (1 - weight) + score * weight)), 3)

