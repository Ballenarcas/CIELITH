"""Monthly spending: aggregation, warning thresholds and the pre-request check.

Everything here is an estimate built from this application's own usage records. It is
not the provider's invoice: provider billing can lag, round differently, or include
calls made outside CIELITH. The cap therefore limits what CIELITH itself will start,
and is not a guaranteed financial limit. Set a limit in the provider console as well.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from app.ai.errors import BudgetExceededError
from app.ai.models import AiSettings, UsageRecord
from app.ai.pricing import CURRENCY, Catalog, ModelPrice
from app.ai.providers.base import Usage
from app.ai.schemas import BudgetOut, ModelUsageOut
from app.core.time import as_utc, utcnow
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

_ZERO = Decimal(0)


def month_start(now: datetime | None = None) -> datetime:
    """First instant of the current month, in UTC (the month boundary used for budgets)."""
    now = (now or utcnow()).astimezone(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spent(db: Session, user: User, now: datetime | None = None) -> Decimal:
    stmt = scope_to_owner(
        select(func.coalesce(func.sum(UsageRecord.cost), 0)), UsageRecord.user_id, user
    ).where(UsageRecord.created_at >= month_start(now))
    return Decimal(str(db.scalar(stmt) or 0))


def summarize(
    db: Session,
    user: User,
    settings: AiSettings,
    thresholds: list[int],
    now: datetime | None = None,
    *,
    fx_estimated: bool,
) -> BudgetOut:
    start = month_start(now)
    estimated = func.sum(case((UsageRecord.usage_source == "estimated", UsageRecord.cost), else_=0))
    rows = db.execute(
        scope_to_owner(
            select(
                UsageRecord.provider,
                UsageRecord.model,
                func.count(),
                func.sum(UsageRecord.input_tokens),
                func.sum(UsageRecord.output_tokens),
                func.sum(UsageRecord.cost),
                estimated,
            ),
            UsageRecord.user_id,
            user,
        )
        .where(UsageRecord.created_at >= start)
        .group_by(UsageRecord.provider, UsageRecord.model)
        .order_by(func.sum(UsageRecord.cost).desc())
    ).all()

    by_model = [
        ModelUsageOut(
            provider=provider,
            model=model,
            requests=int(count),
            input_tokens=int(inp or 0),
            output_tokens=int(out or 0),
            cost_eur=float(cost or 0),
        )
        for provider, model, count, inp, out, cost, _ in rows
    ]
    spent = sum((Decimal(str(row[5] or 0)) for row in rows), _ZERO)
    estimated_total = sum((Decimal(str(row[6] or 0)) for row in rows), _ZERO)
    budget = Decimal(settings.monthly_budget_eur)
    percent = float(spent / budget * 100) if budget > 0 else 100.0
    return BudgetOut(
        month=start.strftime("%Y-%m"),
        budget_eur=float(budget),
        spent_eur=float(spent),
        estimated_eur=float(estimated_total),
        remaining_eur=float(max(budget - spent, _ZERO)),
        percent=round(percent, 2),
        hard_limit_enabled=settings.hard_limit_enabled,
        blocked=settings.hard_limit_enabled and spent >= budget,
        thresholds=thresholds,
        reached=[t for t in thresholds if percent >= t],
        requests=sum(m.requests for m in by_model),
        input_tokens=sum(m.input_tokens for m in by_model),
        output_tokens=sum(m.output_tokens for m in by_model),
        by_model=by_model,
        fx_estimated=fx_estimated,
    )


def lock(db: Session, settings: AiSettings) -> None:
    """Wait for any other check of this user's budget, also in another process, to commit.

    Without it, two requests could both count on the same money.
    """
    db.refresh(settings, with_for_update=True)


def reserve_chat(settings: AiSettings, cost: Decimal, lasts: timedelta) -> None:
    """Keep background work from using what the reply about to start may cost."""
    settings.chat_reserved_eur = cost
    settings.chat_reserved_until = utcnow() + lasts


def release_chat(db: Session, user_id: uuid.UUID) -> None:
    """In the transaction that records the real cost, so there is never a gap."""
    db.execute(
        update(AiSettings)
        .where(AiSettings.user_id == user_id)
        .values(chat_reserved_eur=None, chat_reserved_until=None)
    )


def check_background(
    db: Session,
    user: User,
    settings: AiSettings,
    estimated_cost: Decimal,
    share: Decimal = Decimal(1),
) -> None:
    """Refuse background work over the daily limit, which nothing turns off, or the month's.

    `share` is the part of the day's limit that this work can reach. The caller holds `lock`.
    """
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)  # UTC, like the month
    stmt = select(func.coalesce(func.sum(UsageRecord.cost), 0)).where(
        UsageRecord.user_id == user.id, UsageRecord.background, UsageRecord.created_at >= today
    )
    limit = Decimal(settings.background_daily_eur) * share
    if Decimal(str(db.scalar(stmt) or 0)) + estimated_cost > limit:
        raise BudgetExceededError(f"The daily limit for background work (€{limit:.2f}) is used up.")
    check_beside_chat(db, user, settings, estimated_cost)


def check_beside_chat(
    db: Session, user: User, settings: AiSettings, estimated_cost: Decimal
) -> None:
    """`check_request` for a call that can run while the chat answers."""
    until = settings.chat_reserved_until
    reserved = until is not None and as_utc(until) > utcnow()
    chat = (settings.chat_reserved_eur if reserved else None) or _ZERO
    check_request(db, user, settings, estimated_cost + chat)


def check_request(db: Session, user: User, settings: AiSettings, estimated_cost: Decimal) -> None:
    """Refuse a request that could take the month over budget. The caller holds `lock`.

    `estimated_cost` is a worst case: the estimated input plus the full output limit.
    Without the hard limit nothing is refused; the user has opted out explicitly.
    """
    if not settings.hard_limit_enabled:
        return
    budget = Decimal(settings.monthly_budget_eur)
    spent = month_spent(db, user)
    if spent + estimated_cost > budget:
        raise BudgetExceededError(
            f"This request could exceed your monthly AI budget of €{budget:.2f} "
            f"(estimated spend so far: €{spent:.2f}). Raise the budget or turn off the "
            "spending limit in Settings to continue."
        )


@dataclass(frozen=True)
class UsageInput:
    provider: str
    model: str
    usage: Usage
    source: str  # "provider" or "estimated"
    status: str
    duration_ms: int


def record_usage(
    db: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    data: UsageInput,
    catalog: Catalog,
    price: ModelPrice,
    background: bool = False,
) -> UsageRecord:
    snapshot: dict[str, Any] = catalog.snapshot(price)
    record = UsageRecord(
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        provider=data.provider,
        model=data.model,
        input_tokens=data.usage.input_tokens,
        output_tokens=data.usage.output_tokens,
        cache_read_tokens=data.usage.cache_read_tokens,
        cache_write_tokens=data.usage.cache_write_tokens,
        usage_source=data.source,
        cost=catalog.cost(price, data.usage),
        currency=CURRENCY,
        pricing=snapshot,
        duration_ms=data.duration_ms,
        status=data.status,
        background=background,
    )
    db.add(record)
    db.flush()
    return record
