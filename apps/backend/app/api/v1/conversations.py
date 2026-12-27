import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from app.ai.budget import release_chat
from app.ai.orchestrator import (
    PreparedTurn,
    SessionOpener,
    active_turns,
    longest_turn_seconds,
    prepare_turn,
    run_turn,
)
from app.ai.pricing import Catalog
from app.ai.providers.registry import ProviderRegistry, get_provider_registry
from app.api.deps import CurrentUser, DbDep, Limit, Offset, SettingsDep, get_catalog
from app.core.schemas import Page
from app.database.session import get_session_opener
from app.modules.conversations import service
from app.modules.conversations.models import TITLE_MAX_LENGTH
from app.modules.conversations.schemas import (
    ConversationCreate,
    ConversationOut,
    ConversationUpdate,
    MessageOut,
    MessageSend,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])

RegistryDep = Annotated[ProviderRegistry, Depends(get_provider_registry)]
CatalogDep = Annotated[Catalog, Depends(get_catalog)]
OpenerDep = Annotated[SessionOpener, Depends(get_session_opener)]


@router.get("", response_model=Page[ConversationOut])
def list_conversations(
    user: CurrentUser,
    db: DbDep,
    q: Annotated[str | None, Query(max_length=TITLE_MAX_LENGTH)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[ConversationOut]:
    items, total = service.list_conversations(
        db, user, search=q.strip() if q else None, limit=limit, offset=offset
    )
    return Page(
        items=[ConversationOut.model_validate(c) for c in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=ConversationOut, status_code=201)
def create_conversation(body: ConversationCreate, user: CurrentUser, db: DbDep) -> ConversationOut:
    conversation = service.create_conversation(db, user, title=body.title)
    db.commit()
    return ConversationOut.model_validate(conversation)


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DbDep) -> ConversationOut:
    return ConversationOut.model_validate(service.get_conversation(db, user, conversation_id))


@router.patch("/{conversation_id}", response_model=ConversationOut)
def rename_conversation(
    conversation_id: uuid.UUID, body: ConversationUpdate, user: CurrentUser, db: DbDep
) -> ConversationOut:
    conversation = service.rename_conversation(db, user, conversation_id, body.title)
    db.commit()
    return ConversationOut.model_validate(conversation)


@router.delete("/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    service.delete_conversation(db, user, conversation_id)
    db.commit()
    return Response(status_code=204)


@router.get("/{conversation_id}/messages", response_model=Page[MessageOut])
def list_messages(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[MessageOut]:
    """Newest first; reverse a page to display it chronologically."""
    items, total = service.list_messages(db, user, conversation_id, limit=limit, offset=offset)
    return Page(
        items=[MessageOut.model_validate(m) for m in items],
        total=total,
        limit=limit,
        offset=offset,
    )


class ReplyStream(StreamingResponse):
    """A reply as server-sent events, which frees the user's generation slot in every case, and
    the money reserved for it.

    `run_turn` frees them itself, but only once it has started. If the client goes away
    before the first event, the generator never runs and its `finally` never does either.
    """

    def __init__(self, turn: PreparedTurn, open_session: SessionOpener) -> None:
        self._turn = turn
        self._open_session = open_session
        self._started = False
        super().__init__(
            self._events(open_session),
            media_type="text/event-stream",
            # Stop proxies from buffering or caching the stream.
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    async def _events(self, open_session: SessionOpener) -> AsyncIterator[str]:
        self._started = True
        async for name, payload in run_turn(self._turn, open_session):
            yield f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            if not self._started:
                active_turns.release(self._turn.user_id)
                # Not awaited, like in `run_turn`: this may be a cancelled request.
                with self._open_session() as db:
                    release_chat(db, self._turn.user_id)
                    db.commit()


@router.post("/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: uuid.UUID,
    body: MessageSend,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    registry: RegistryDep,
    catalog: CatalogDep,
    open_session: OpenerDep,
) -> StreamingResponse:
    """Send a message (or retry the last one) and stream the reply as server-sent events.

    Anything that can refuse the request (ownership, budget, missing API key, limits)
    is reported as a normal JSON error before the stream starts.
    """
    active_turns.acquire(user.id, stale_after=longest_turn_seconds(settings))
    try:
        turn = await run_in_threadpool(
            prepare_turn,
            db,
            user,
            conversation_id,
            body.content,
            spoken=body.spoken,
            config=settings,
            registry=registry,
            catalog=catalog,
        )
    except BaseException:
        active_turns.release(user.id)
        raise
    return ReplyStream(turn, open_session)
