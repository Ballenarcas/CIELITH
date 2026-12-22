"""What the assistant did and what the owner decided: the audit log, readable. Read-only."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import actions
from app.ai.models import Approval, AssistantAction
from app.ai.schemas import ActivityOut
from app.modules.audit import service as audit
from app.modules.mail.models import Email
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner


def list_activity(
    db: Session, user: User, *, limit: int, offset: int
) -> tuple[list[ActivityOut], int]:
    """One page of the user's audit entries, newest first, and the total.

    The log keeps no names, so they come from the action or the approval of each entry.
    Those go with their conversation: afterwards the entry stays, without a name.
    """
    entries, total = audit.list_entries(db, user.id, limit=limit, offset=offset)
    changed = db.scalars(
        scope_to_owner(select(AssistantAction), AssistantAction.user_id, user)
        .where(AssistantAction.entity_id.in_({e.entity_id for e in entries if e.entity_id}))
        .order_by(AssistantAction.created_at)  # the last name an item had wins
    )
    names = {action.entity_id: actions.to_out(action).label for action in changed}
    answered = db.scalars(
        scope_to_owner(select(Email), Email.user_id, user).where(
            Email.id.in_({e.entity_id for e in entries if e.entity == "email"})
        )
    )
    names |= {email.id: actions.cut(email.subject) for email in answered}
    asked = db.scalars(
        scope_to_owner(select(Approval), Approval.user_id, user).where(
            Approval.id.in_({e.approval_id for e in entries if e.approval_id})
        )
    )
    requests = {approval.id: _requested(approval) for approval in asked}
    items = []
    for entry in entries:
        out = ActivityOut.model_validate(entry)
        out.label = names.get(entry.entity_id) or requests.get(entry.approval_id)
        items.append(out)
    return items, total


def _requested(approval: Approval) -> str | None:
    """The item a request is about, or the name of the one it would create."""
    args = approval.args
    new = args.get("title") or args.get("text") or args.get("content")
    return approval.label or actions.label("memory", {"content": new}) or None  # cut if long
