from fastapi import APIRouter

from app.ai import calendar
from app.ai.tools import calendar_enabled
from app.api.deps import CurrentUser, DbDep, SettingsDep
from app.core.time import as_utc, user_zone, utcnow
from app.modules.briefing import service
from app.modules.briefing.schemas import BriefingItem, BriefingOut
from app.modules.users.service import get_settings_for

router = APIRouter(prefix="/briefing", tags=["briefing"])


@router.get("", response_model=BriefingOut)
def briefing(user: CurrentUser, db: DbDep, settings: SettingsDep) -> BriefingOut:
    """The calendar is read each time and never stored."""
    zone, _ = user_zone(get_settings_for(db, user.id).timezone)
    today = utcnow().astimezone(zone).date()
    items = [
        BriefingItem(
            kind="reminder", time=f"{as_utc(r.remind_at).astimezone(zone):%H:%M}", text=r.text
        )
        for r in service.reminders_today(db, user)
    ]
    failed = incomplete = False
    if calendar_enabled(user):
        try:
            events, unreadable = calendar.read_events(settings.calendar_ics_url.split(), zone)
        except calendar.CalendarError:
            events, unreadable = [], 1
        failed = unreadable > 0
        for start, _, event in calendar.between(events, zone, today, today):
            timed = not event.all_day and start.date() == today
            items.append(
                BriefingItem(
                    kind="event", time=f"{start:%H:%M}" if timed else None, text=event.title
                )
            )
        incomplete = any(event.incomplete for event in events)
    items.sort(key=lambda item: item.time or "")
    return BriefingOut(
        items=items,
        emails=service.emails_to_answer(db, user),
        calendar_failed=failed,
        calendar_incomplete=incomplete,
    )
