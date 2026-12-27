"""The process that reads the owner's inbox, sorts it and sends the replies they approved:
`python -m app.mail_worker`.

See ADR 0012 and 0015.

Apart from `app.worker`, so a slow mail server never delays a reminder. It is the only
process that needs the mailbox password.
"""

import logging
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable
from functools import partial
from typing import Literal

from app.ai.background import BackgroundModel
from app.ai.mail_triage import sort_new
from app.ai.mail_writer import propose_drafts
from app.ai.providers.registry import ProviderRegistry
from app.api.deps import get_catalog
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import get_session_opener
from app.demo import demo_inbox
from app.modules.mail import replies, service, smtp
from app.modules.mail.imap import open_inbox

logger = logging.getLogger(__name__)

CHECK_SECONDS = 300.0
# A server may block an account that keeps sending a wrong password.
REJECTED_SECONDS = 3600.0
# How often to look for what the owner is waiting for: an approved reply or an import.
SEND_SECONDS = 2.0
SEND_ERROR_SECONDS = 60.0


def _log(what: str, failure: Exception) -> None:
    # Never the message: it can quote an email, which is untrusted and private.
    trace = "".join(traceback.format_tb(failure.__traceback__))
    logger.error("Mail: %s failed (%s)\n%s", what, type(failure).__name__, trace)


def _account(settings: Settings) -> str:
    return f"{settings.mail_username}@{settings.mail_imap_host}"


def check_once(
    open_session: service.SessionOpener,
    settings: Settings,
    stopping: Callable[[], bool] = lambda: False,
) -> float:
    """Returns how long to wait. Never raises: the next check starts from the same place."""
    error: str | None = None
    connect = partial(
        open_inbox,
        settings.mail_imap_host,
        settings.mail_imap_port,
        settings.mail_username,
        settings.mail_password,
    )
    try:
        with open_session() as db:
            service.erase_old_content(db)
            db.commit()
        error = service.check(
            open_session,
            # The demo never reaches the network, whatever the servers are.
            demo_inbox if settings.demo_mode else connect,
            owner_email=settings.mail_user_email,
            account=_account(settings),
            send_from=settings.mail_username if settings.mail_smtp_host else None,
            stopping=stopping,
        )
    except Exception as failure:
        _log("check", failure)
    return REJECTED_SECONDS if error == "auth" else CHECK_SECONDS


def sort_once(
    open_session: service.SessionOpener,
    settings: Settings,
    model: BackgroundModel,
    stopping: Callable[[], bool],
) -> None:
    """Then the drafts. Never raises, like `check_once`: what is left waits for the next check."""
    try:
        sort_new(open_session, model, settings.mail_user_email, stopping)
        propose_drafts(open_session, model, settings.mail_user_email, stopping)
    except Exception as failure:
        _log("sorting", failure)


def send_once(open_session: service.SessionOpener, settings: Settings) -> float:
    """Send one approved reply. Returns how long to wait. Never raises."""
    try:
        with open_session() as db:
            replies.close_overdue(db)
            db.commit()
            owner = service.get_owner(db, settings.mail_user_email)
            claimed = owner and replies.claim(db, owner, _account(settings))
            db.commit()  # from here on, nothing can start a second attempt
        if not claimed:
            return SEND_SECONDS
        reply_id, message = claimed
        if message is None:
            with open_session() as db:
                replies.finish(db, reply_id, "failed", "files")
                db.commit()
            return 0
        status: Literal["sent", "failed", "review"] = "review"
        error: str | None = None
        try:
            if not settings.demo_mode:  # there it is only written down as sent
                smtp.send(
                    settings.mail_smtp_host,
                    settings.mail_smtp_port,
                    settings.mail_username,
                    settings.mail_password,
                    message,
                )
            status = "sent"
        except smtp.NotSentError as failure:
            status, error = "failed", failure.kind
        except Exception as failure:  # it may have left: only the owner can tell
            _log("sending", failure)
        logger.info("Mail: reply %s: %s", reply_id, error or status)
        with open_session() as db:
            replies.finish(db, reply_id, status, error)
            db.commit()
        return 0
    except Exception as failure:
        _log("the queue of replies", failure)
        return SEND_ERROR_SECONDS


def _keep_sending(
    open_session: service.SessionOpener, settings: Settings, stopping: threading.Event
) -> None:
    """In its own thread, so a long check never delays a reply."""
    while not stopping.is_set():
        stopping.wait(send_once(open_session, settings))


def import_waiting(open_session: service.SessionOpener, settings: Settings) -> bool:
    """Whether the owner asked for older email that has not come yet. Never raises."""
    try:
        with open_session() as db:
            return service.import_waiting(db, settings.mail_user_email, _account(settings))
    except Exception as failure:
        _log("looking for an import", failure)
        return True  # the next check finds out, and after it `tried` avoids insisting


def pause(
    open_session: service.SessionOpener,
    settings: Settings,
    seconds: float,
    stopping: threading.Event,
    *,
    tried: bool,
) -> None:
    """Until the next check or, unless one was just tried in vain, until an import is asked."""
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        if stopping.wait(left if tried else min(left, SEND_SECONDS)):
            return
        if not tried and import_waiting(open_session, settings):
            return


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    if not settings.mail_enabled:
        logger.error("Mail is not configured: set the MAIL_ variables (see .env.example)")
        return 2
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    open_session = get_session_opener()
    model = BackgroundModel(
        open_session,
        config=settings,
        registry=ProviderRegistry(settings, max_retries=0),
        load_catalog=lambda: get_catalog(settings),
    )
    sender = threading.Thread(target=_keep_sending, args=(open_session, settings, stopping))
    if settings.mail_smtp_host:
        sender.start()
    logger.info("Mail worker started")
    while not stopping.is_set():
        wait = check_once(open_session, settings, stopping.is_set)
        tried = import_waiting(open_session, settings)
        sort_once(open_session, settings, model, stopping.is_set)
        pause(open_session, settings, wait, stopping, tried=tried)
    model.close()
    if settings.mail_smtp_host:
        sender.join()  # one that is being sent is finished first
    logger.info("Mail worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
