"""Notices that reach the owner's devices with the app closed. See ADR 0013.

A notification only says what kind of thing waits. That is all that is passed around here, so
no sender, subject or text can end up in one.
"""

import logging
import uuid
from typing import Literal

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utcnow
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.notifications.service import notify
from app.modules.push import webpush
from app.modules.push.errors import PushOffError, PushRefusedError
from app.modules.push.models import PushDevice
from app.modules.push.schemas import PushDeviceIn
from app.modules.users.models import User

logger = logging.getLogger(__name__)

JOB_KIND = "push"
# The words are in the service worker of the app (apps/frontend/public/sw.js).
Kind = Literal["reminder", "mail", "approval", "briefing", "event", "problem"]
# Seconds that the push service keeps it for a device that is off. An approval expires sooner.
KEPT: dict[Kind, int] = {
    "reminder": 86_400,
    "mail": 86_400,
    "approval": 900,
    "briefing": 43_200,
    "event": 900,
    "problem": 86_400,
}


def public_key() -> str | None:
    private = get_settings().push_private_key
    return webpush.public_key(private) if private else None


def register(db: Session, user: User, session_id: uuid.UUID, device: PushDeviceIn) -> None:
    """Send notices to this browser from now on. Asking again changes nothing."""
    if not get_settings().push_private_key:
        raise PushOffError
    # Whoever used this browser before: it now belongs to the account that is signed in.
    known = db.scalar(select(PushDevice).where(PushDevice.endpoint == device.endpoint))
    db.execute(
        delete(PushDevice).where(
            PushDevice.session_id == session_id, PushDevice.endpoint != device.endpoint
        )
    )
    if known is None:
        known = PushDevice(endpoint=device.endpoint)
        db.add(known)
    known.user_id = user.id
    known.session_id = session_id
    known.p256dh = device.p256dh
    known.auth = device.auth
    db.flush()


def forget(db: Session, session_id: uuid.UUID) -> None:
    db.execute(delete(PushDevice).where(PushDevice.session_id == session_id))


def announce(db: Session, user_id: uuid.UUID, kind: Kind) -> None:
    """One job for each device, so one that fails is tried again alone.

    `urgent`, because the job that calls this has already waited for the quiet hours. A problem
    is found at any time and by any process, so it waits for their end here.
    """
    user = db.get_one(User, user_id)
    for device_id in db.scalars(select(PushDevice.id).where(PushDevice.user_id == user_id)):
        payload = {"device_id": str(device_id), "kind": kind}
        enqueue(db, user, kind=JOB_KIND, payload=payload, urgent=kind != "problem")


def report_problem(
    db: Session, user_id: uuid.UUID, *, kind: str, text: str, link: str | None = None
) -> None:
    """Something stopped working and only the owner can see to it: the bell and their devices."""
    notify(db, user_id, kind=kind, text=text, link=link)
    announce(db, user_id, "problem")


def deliver(db: Session, job: Job) -> None:
    """Job handler. If it runs twice, the device replaces the first notification."""
    device = db.scalar(
        select(PushDevice).where(
            PushDevice.id == uuid.UUID(job.payload["device_id"]),
            PushDevice.user_id == job.user_id,
        )
    )
    if device is None:
        return
    private = get_settings().push_private_key
    if not private:
        logger.warning("Notification not sent: PUSH_PRIVATE_KEY is empty")
        return
    kind: Kind = job.payload["kind"]
    status = webpush.send(
        device.endpoint,
        device.p256dh,
        device.auth,
        kind.encode(),
        private=private,
        ttl=KEPT[kind],
        now=utcnow(),
    )
    if status in (404, 410):  # turned off in the browser, or uninstalled
        db.delete(device)
        db.flush()
    elif not 200 <= status < 300:
        # Never the whole address: whoever has it could write to the push service.
        host = httpx.URL(device.endpoint).host
        logger.warning("The push service %s answered %d", host, status)
        raise PushRefusedError
