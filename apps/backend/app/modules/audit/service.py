"""The append-only audit log: write an entry and check the chain. See ADR 0006."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.audit.models import AuditEntry

GENESIS = "0" * 64
# Any fixed number: it names the one lock that puts entries in order.
_LOCK_KEY = 0x41554449


def digest(value: Any) -> str:
    """SHA-256 of a JSON value in one canonical form."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _utc(value: datetime) -> str:
    # SQLite hands back naive values that are stored as UTC.
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    return aware.astimezone(UTC).isoformat()


def _hash(entry: AuditEntry) -> str:
    def text_or_none(value: object) -> str | None:
        return None if value is None else str(value)

    return digest(
        {
            "user_id": str(entry.user_id),
            "actor": entry.actor,
            "action": entry.action,
            "tier": entry.tier,
            "provenance": entry.provenance,
            "approval_id": text_or_none(entry.approval_id),
            "outcome": entry.outcome,
            "entity": entry.entity,
            "entity_id": text_or_none(entry.entity_id),
            "args_hash": entry.args_hash,
            "created_at": _utc(entry.created_at),
            "prev_hash": entry.prev_hash,
        }
    )


def lock(db: Session) -> None:
    """One writer at a time until commit, so two entries never chain to the same one.

    A caller that locks other rows before it records takes this first: always in the same
    order, they cannot deadlock.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def record(
    db: Session,
    user_id: uuid.UUID,
    *,
    actor: str,
    action: str,
    outcome: str,
    provenance: str = "owner",
    tier: str | None = None,
    entity: str | None = None,
    entity_id: uuid.UUID | None = None,
    args: Any = None,
    args_hash: str | None = None,
    approval_id: uuid.UUID | None = None,
) -> AuditEntry:
    """Add an entry in the caller's transaction, so it commits with the decision it records.

    `args` is hashed and never stored; pass `args_hash` instead if it is already hashed.
    """
    lock(db)
    last = db.scalar(select(AuditEntry.hash).order_by(AuditEntry.seq.desc()).limit(1))
    entry = AuditEntry(
        user_id=user_id,
        actor=actor,
        action=action,
        tier=tier,
        provenance=provenance,
        approval_id=approval_id,
        outcome=outcome,
        entity=entity,
        entity_id=entity_id,
        args_hash=args_hash if args is None else digest(args),
        created_at=utcnow(),
        prev_hash=last or GENESIS,
    )
    entry.hash = _hash(entry)
    db.add(entry)
    db.flush()
    return entry


def list_entries(
    db: Session, user_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[AuditEntry], int]:
    """One page of the user's entries, newest first, and the total."""
    stmt = select(AuditEntry).where(AuditEntry.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = stmt.order_by(AuditEntry.seq.desc()).limit(limit).offset(offset)
    return list(db.scalars(page)), total


def verify(db: Session) -> tuple[int, int | None, str]:
    """Check the whole chain: (entries, the first broken one or None, the latest hash)."""
    expected = GENESIS
    count = 0
    for entry in db.scalars(
        select(AuditEntry).order_by(AuditEntry.seq).execution_options(yield_per=500)
    ):
        if entry.prev_hash != expected or _hash(entry) != entry.hash:
            return count, entry.seq, expected
        expected = entry.hash
        count += 1
    return count, None, expected
