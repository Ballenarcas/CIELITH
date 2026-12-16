from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.deps import CurrentUser, DbDep
from app.modules.search import SearchHit, search

router = APIRouter(prefix="/search", tags=["search"])


class SearchResponse(BaseModel):
    items: list[SearchHit]


@router.get("", response_model=SearchResponse)
def search_everything(
    user: CurrentUser,
    db: DbDep,
    q: Annotated[str, Query(min_length=1, max_length=120)],
) -> SearchResponse:
    query = q.strip()
    return SearchResponse(items=search(db, user, query) if query else [])
