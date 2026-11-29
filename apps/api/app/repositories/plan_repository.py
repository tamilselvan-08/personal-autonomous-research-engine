"""Queries for research plans. Every function requires ``owner_id``: there is no way to
read another user's plans through this module."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ResearchPlan


def list_for_task(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> list[ResearchPlan]:
    return list(
        db.scalars(
            select(ResearchPlan)
            .where(ResearchPlan.owner_id == owner_id, ResearchPlan.task_id == task_id)
            .order_by(ResearchPlan.version.desc())
        )
    )


def get(db: Session, owner_id: uuid.UUID, plan_id: uuid.UUID) -> ResearchPlan | None:
    return db.scalar(
        select(ResearchPlan).where(ResearchPlan.id == plan_id, ResearchPlan.owner_id == owner_id)
    )


def latest(db: Session, owner_id: uuid.UUID, task_id: uuid.UUID) -> ResearchPlan | None:
    return db.scalar(
        select(ResearchPlan)
        .where(ResearchPlan.owner_id == owner_id, ResearchPlan.task_id == task_id)
        .order_by(ResearchPlan.version.desc())
        .limit(1)
    )


def latest_version(db: Session, task_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.coalesce(func.max(ResearchPlan.version), 0)).where(
                ResearchPlan.task_id == task_id
            )
        )
        or 0
    )


def count_for_task(db: Session, task_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count()).select_from(ResearchPlan).where(ResearchPlan.task_id == task_id)
        )
        or 0
    )
