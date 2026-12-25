import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.api.deps import CurrentUser, DbDep, Limit, Offset
from app.core.schemas import Page
from app.modules.tasks import service
from app.modules.tasks.models import TITLE_MAX_LENGTH, TaskStatus
from app.modules.tasks.schemas import TaskCreate, TaskOut, TaskUpdate

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=Page[TaskOut])
def list_tasks(
    user: CurrentUser,
    db: DbDep,
    status: TaskStatus | None = None,
    open: Annotated[bool, Query(description="Only tasks that are not done.")] = False,  # noqa: A002
    due_from: Annotated[date | None, Query(description="Inclusive; excludes undated.")] = None,
    due_to: Annotated[date | None, Query(description="Inclusive; excludes undated.")] = None,
    or_in_progress: Annotated[
        bool, Query(description="Also those in progress, whatever their date.")
    ] = False,
    q: Annotated[str | None, Query(max_length=TITLE_MAX_LENGTH)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[TaskOut]:
    items, total = service.list_tasks(
        db,
        user,
        status=status,
        open_only=open,
        due_from=due_from,
        due_to=due_to,
        or_in_progress=or_in_progress,
        search=q.strip() if q else None,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[TaskOut.model_validate(t) for t in items], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=TaskOut, status_code=201)
def create_task(body: TaskCreate, user: CurrentUser, db: DbDep) -> TaskOut:
    task = service.create_task(db, user, **body.model_dump())
    db.commit()
    return TaskOut.model_validate(task)


@router.get("/{task_id}", response_model=TaskOut)
def get_task(task_id: uuid.UUID, user: CurrentUser, db: DbDep) -> TaskOut:
    return TaskOut.model_validate(service.get_task(db, user, task_id))


@router.patch("/{task_id}", response_model=TaskOut)
def update_task(task_id: uuid.UUID, body: TaskUpdate, user: CurrentUser, db: DbDep) -> TaskOut:
    task = service.update_task(db, user, task_id, body.model_dump(exclude_unset=True))
    db.commit()
    return TaskOut.model_validate(task)


@router.delete("/{task_id}", status_code=204)
def delete_task(task_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    service.delete_task(db, user, task_id)
    db.commit()
    return Response(status_code=204)
