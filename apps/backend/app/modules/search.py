"""Search across everything the user owns. Composes the feature services; owns no data."""

import uuid
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.modules.tasks.service import list_tasks
from app.modules.users.models import User


class SearchHit(BaseModel):
    type: Literal["task"]
    id: uuid.UUID
    title: str
    detail: str  # small secondary label: the status


def search(db: Session, user: User, query: str, *, per_type: int = 5) -> list[SearchHit]:
    """Up to `per_type` hits of each kind; tasks are the only kind so far."""
    tasks, _ = list_tasks(db, user, search=query, limit=per_type, offset=0)
    return [SearchHit(type="task", id=t.id, title=t.title, detail=t.status) for t in tasks]
