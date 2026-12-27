"""The background process that runs jobs: `python -m app.worker`. See ADR 0004.

It makes no model calls: `app.mail_worker` does.
"""

import logging
import signal
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai import approvals, calendar_notices
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import get_session_opener
from app.demo import EVENT_KIND, show_event
from app.modules.briefing import service as briefing
from app.modules.events import queue
from app.modules.events.models import Job
from app.modules.mail import service as mail
from app.modules.push import service as push
from app.modules.reminders import service as reminders
from app.modules.users import models as _user_models  # noqa: F401  (jobs refer to users)

logger = logging.getLogger(__name__)

# A handler only flushes: the worker commits its changes together with the end of the job.
# It can run more than once, but only one run is ever committed.
Handler = Callable[[Session, Job], None]
SessionOpener = Callable[[], AbstractContextManager[Session]]

# Job kind -> handler.
HANDLERS: dict[str, Handler] = {
    reminders.JOB_KIND: reminders.deliver,
    mail.JOB_KIND: mail.deliver_notice,
    approvals.JOB_KIND: approvals.announce_waiting,
    push.JOB_KIND: push.deliver,
    briefing.JOB_KIND: briefing.deliver,
    calendar_notices.JOB_KIND: calendar_notices.deliver,
    EVENT_KIND: show_event,  # only the demo creates these
}

POLL_SECONDS = 1.0
ERROR_WAIT_SECONDS = 5.0


class UnknownJobKindError(Exception):
    pass


@contextmanager
def _renewing_lease(open_session: SessionOpener, job: Job) -> Iterator[None]:
    """Keep the job ours while it runs, from a second thread.

    shortcut: a handler that hangs keeps its job for ever. The only one that waits for the
    network, `push.deliver`, has its own time limit; so must any other that does.
    """
    finished = threading.Event()

    def renew() -> None:
        while not finished.wait(queue.LEASE.total_seconds() / 3):
            try:
                with open_session() as db:
                    held = queue.renew(db, job)
                    db.commit()
            except SQLAlchemyError as error:
                logger.warning("Job %s: lease not renewed (%s)", job.id, type(error).__name__)
                continue
            if not held:
                return

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()


def run_next(open_session: SessionOpener, handlers: Mapping[str, Handler]) -> bool:
    """Run one due job. False if there was none."""
    with open_session() as db:
        job = queue.claim(db)
        db.commit()
    if job is None:
        return False
    with _renewing_lease(open_session, job):
        try:
            with open_session() as db:
                if job.kind not in handlers:
                    raise UnknownJobKindError
                handlers[job.kind](db, job)
                if queue.complete(db, job):
                    db.commit()
                else:
                    db.rollback()
                    logger.warning("Job %s: taken over by another worker, discarded", job.id)
        except Exception as error:
            # Never the message: it can quote the payload, which is untrusted and private.
            name = type(error).__name__
            logger.error(
                "Job %s: attempt %d of %d failed (%s)\n%s",
                job.id,
                job.attempts,
                job.max_attempts,
                name,
                "".join(traceback.format_tb(error.__traceback__)),
            )
            with open_session() as db:
                queue.fail(db, job, name)
                db.commit()
    return True


def run(
    open_session: SessionOpener, handlers: Mapping[str, Handler], stopping: Callable[[], bool]
) -> None:
    """Run jobs as they fall due, until told to stop. The current job is finished first."""
    while not stopping():
        try:
            worked = run_next(open_session, handlers)
        except SQLAlchemyError as error:
            # An interrupted job comes back when its lease expires.
            logger.warning(
                "Queue not available, is the database up and migrated? (%s)", type(error).__name__
            )
            time.sleep(ERROR_WAIT_SECONDS)
            continue
        if not worked:
            time.sleep(POLL_SECONDS)


def _keep_looking(open_session: SessionOpener, config: Settings, stop: threading.Event) -> None:
    """In its own thread, so a slow calendar never delays a reminder."""
    while not stop.is_set():
        stop.wait(calendar_notices.look(open_session, config))


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    open_session = get_session_opener()
    if settings.calendar_ics_url:
        # A daemon: a download that is under way must not hold the end of the process.
        threading.Thread(
            target=_keep_looking, args=(open_session, settings, stopping), daemon=True
        ).start()
    logger.info("Worker started")
    run(open_session, HANDLERS, stopping.is_set)
    logger.info("Worker stopped")


if __name__ == "__main__":
    main()
