"""Tell the owner that an event of their calendar is about to start. See ADR 0022.

The worker looks every minute at what `calendar` keeps, so the calendar is downloaded every
five. An event becomes one of ours (`record_event`) only when its notice is due: one that is
moved or cancelled before then needs nothing undone. Titles are shown, never read by a model.
"""

import hashlib
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import calendar
from app.core.config import Settings
from app.core.time import user_zone, utcnow
from app.modules.events.models import Event, Job
from app.modules.events.service import record_event
from app.modules.mail.parsing import one_line
from app.modules.mail.service import SessionOpener, get_owner
from app.modules.notifications.service import notify
from app.modules.push import service as push
from app.modules.users.service import get_settings_for

logger = logging.getLogger(__name__)

SOURCE = "calendar"
JOB_KIND = "event_soon"
LOOK_SECONDS = 60.0
FAILED_SECONDS = 300.0
TITLE_CHARS = 200


def look(open_session: SessionOpener, config: Settings) -> float:
    """Record what is about to start. Returns how long to wait. Never raises."""
    try:
        with open_session() as db:
            owner = get_owner(db, config.calendar_ics_user_email)
            settings = get_settings_for(db, owner.id) if owner is not None else None
            if owner is None or settings is None or settings.event_notice_minutes is None:
                return LOOK_SECONDS
            zone, _ = user_zone(settings.timezone)
            before = timedelta(minutes=settings.event_notice_minutes)
        # Without a connection to the database: a calendar can take seconds.
        events, failed = calendar.read_events(config.calendar_ics_url.split(), zone)
        now = utcnow()
        days = now.astimezone(zone).date(), (now + before).astimezone(zone).date()
        for start, _, event in calendar.between(events, zone, *days):
            if event.all_day or not now < start <= now + before:
                continue
            title = one_line(event.title)[:TITLE_CHARS]
            key = hashlib.sha256(f"{start.timestamp()} {title}".encode()).hexdigest()
            with open_session() as db:
                payload = {"title": title, "start": start.isoformat()}
                record_event(
                    db, owner, source=SOURCE, external_id=key, kind=JOB_KIND, payload=payload
                )
                db.commit()
        return FAILED_SECONDS if failed else LOOK_SECONDS
    except Exception as error:
        # Never the message: it could hold the address of the calendar, which is a password.
        logger.warning("Calendar: not looked at (%s)", type(error).__name__)
        return FAILED_SECONDS


def deliver(db: Session, job: Job) -> None:
    """Job handler. The quiet hours may have held it until the event had already started."""
    event = db.scalars(
        select(Event).where(Event.id == job.event_id, Event.user_id == job.user_id)
    ).one()
    start = datetime.fromisoformat(event.payload["start"])
    if start <= utcnow():
        return
    text = f"At {start:%H:%M}: {event.payload['title']}"
    notify(db, job.user_id, kind=JOB_KIND, text=text, link="/")
    push.announce(db, job.user_id, "event")
