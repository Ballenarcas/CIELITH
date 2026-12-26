"""Changes that wait for the owner's approval. See ADR 0005.

An approval keeps the exact arguments the model sent and a hash of them. Deciding needs that
hash back, so what runs is what the owner saw. It works once and expires. The model has no
way to approve: only the API does, for the signed-in owner.
"""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.errors import (
    ApprovalAlreadyDecidedError,
    ApprovalExpiredError,
    ApprovalMismatchError,
    ApprovalNotFoundError,
)
from app.ai.models import Approval
from app.ai.schemas import ApprovalOut
from app.core.time import as_utc, utcnow
from app.modules.audit import service as audit
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.push import service as push
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

APPROVAL_TTL = timedelta(minutes=15)
JOB_KIND = "approval_waits"
# An owner who is looking at the chat decides before this, and needs no notification.
ANNOUNCED_AFTER = timedelta(minutes=1)


def propose(
    db: Session,
    user: User,
    conversation_id: uuid.UUID,
    *,
    tool: str,
    tier: str,
    provenance: str,
    label: str | None,
    args: dict[str, Any],
) -> Approval:
    """Store a change for the owner to decide. Flushes; the caller commits."""
    created_at = conversations.next_timestamp(db, conversation_id, Approval)
    approval = Approval(
        user_id=user.id,
        conversation_id=conversation_id,
        tool=tool,
        tier=tier,
        provenance=provenance,
        label=label,
        args=args,
        args_hash=audit.digest(args),
        created_at=created_at,
        expires_at=created_at + APPROVAL_TTL,
    )
    db.add(approval)
    db.flush()
    log(db, approval, actor="assistant", outcome="proposed")
    enqueue(
        db,
        user,
        kind=JOB_KIND,
        payload={"approval_id": str(approval.id)},
        run_at=utcnow() + ANNOUNCED_AFTER,
    )
    return approval


def announce_waiting(db: Session, job: Job) -> None:
    """Job handler: tell the owner's devices, if the approval can still be decided."""
    approval = db.scalar(
        select(Approval).where(
            Approval.id == uuid.UUID(job.payload["approval_id"]), Approval.user_id == job.user_id
        )
    )
    if approval is not None and approval.status == "pending" and not _expired(approval):
        push.announce(db, approval.user_id, "approval")


def log(db: Session, approval: Approval, *, actor: str, outcome: str) -> None:
    audit.record(
        db,
        approval.user_id,
        actor=actor,
        action=approval.tool,
        tier=approval.tier,
        provenance=approval.provenance,
        outcome=outcome,
        args=approval.args,
        approval_id=approval.id,
    )


def _expired(approval: Approval) -> bool:
    return approval.status == "pending" and as_utc(approval.expires_at) <= utcnow()


def claim(db: Session, user: User, approval_id: uuid.UUID, args_hash: str | None) -> Approval:
    """Lock an approval that can still be decided, or refuse.

    Pass the hash the owner saw to approve, None to deny. A refusal for expiry or for a hash
    that does not match is logged first: the caller commits it.
    """
    audit.lock(db)
    stmt = scope_to_owner(select(Approval), Approval.user_id, user).where(
        Approval.id == approval_id
    )
    found = db.scalar(stmt)
    if found is None:
        raise ApprovalNotFoundError()
    # The conversation first, like the end of a turn does, so the two never deadlock.
    db.execute(
        select(Conversation.id).where(Conversation.id == found.conversation_id).with_for_update()
    )
    approval: Approval | None = db.scalar(
        stmt.with_for_update().execution_options(populate_existing=True)
    )
    if approval is None:
        raise ApprovalNotFoundError()
    if approval.status != "pending":
        raise ApprovalAlreadyDecidedError()
    if _expired(approval):
        close(db, approval, "expired")
        log(db, approval, actor="owner", outcome="expired")
        raise ApprovalExpiredError()
    if args_hash is not None and not (
        args_hash == approval.args_hash == audit.digest(approval.args)
    ):
        log(db, approval, actor="owner", outcome="blocked")
        raise ApprovalMismatchError()
    return approval


def close(db: Session, approval: Approval, status: str) -> None:
    approval.status = status
    approval.decided_at = utcnow()
    db.flush()


def deny(db: Session, user: User, approval_id: uuid.UUID) -> Approval:
    approval = claim(db, user, approval_id, None)
    close(db, approval, "denied")
    log(db, approval, actor="owner", outcome="denied")
    return approval


def to_out(approval: Approval) -> ApprovalOut:
    out = ApprovalOut.model_validate(approval)
    return out.model_copy(update={"status": "expired"}) if _expired(approval) else out


def list_approvals(
    db: Session, user: User, conversation_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[Approval], int]:
    """One page of a conversation's approvals, oldest first, and the total."""
    conversations.get_conversation(db, user, conversation_id)  # ownership: 404 otherwise
    stmt = scope_to_owner(select(Approval), Approval.user_id, user).where(
        Approval.conversation_id == conversation_id
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = stmt.order_by(Approval.created_at, Approval.id).limit(limit).offset(offset)
    return list(db.scalars(page)), total


def waiting(db: Session, user: User) -> list[uuid.UUID]:
    """Those that would be announced now: the Windows app asks for them (ADR 0020)."""
    now = utcnow()
    stmt = scope_to_owner(select(Approval.id), Approval.user_id, user).where(
        Approval.status == "pending",
        Approval.created_at <= now - ANNOUNCED_AFTER,
        Approval.expires_at > now,
    )
    return list(db.scalars(stmt))
