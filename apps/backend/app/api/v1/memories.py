import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.api.deps import CurrentUser, DbDep, Limit, Offset
from app.core.schemas import Page
from app.modules.memories import service
from app.modules.memories.schemas import MemoryCreate, MemoryOut, MemoryUpdate

router = APIRouter(prefix="/memories", tags=["memories"])


@router.get("", response_model=Page[MemoryOut])
def list_memories(
    user: CurrentUser,
    db: DbDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    pinned: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[MemoryOut]:
    items, total = service.list_memories(
        db, user, search=q.strip() if q else None, pinned=pinned, limit=limit, offset=offset
    )
    return Page(
        items=[MemoryOut.model_validate(m) for m in items], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=MemoryOut, status_code=201)
def create_memory(body: MemoryCreate, user: CurrentUser, db: DbDep) -> MemoryOut:
    memory = service.create_memory(db, user, **body.model_dump())
    db.commit()
    return MemoryOut.model_validate(memory)


@router.get("/{memory_id}", response_model=MemoryOut)
def get_memory(memory_id: uuid.UUID, user: CurrentUser, db: DbDep) -> MemoryOut:
    return MemoryOut.model_validate(service.get_memory(db, user, memory_id))


@router.patch("/{memory_id}", response_model=MemoryOut)
def update_memory(
    memory_id: uuid.UUID, body: MemoryUpdate, user: CurrentUser, db: DbDep
) -> MemoryOut:
    memory = service.update_memory(db, user, memory_id, body.model_dump(exclude_unset=True))
    db.commit()
    return MemoryOut.model_validate(memory)


@router.delete("/{memory_id}", status_code=204)
def delete_memory(memory_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    service.delete_memory(db, user, memory_id)
    db.commit()
    return Response(status_code=204)
