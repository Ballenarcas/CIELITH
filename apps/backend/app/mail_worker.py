"""The process that reads the owner's inbox: `python -m app.mail_worker`. See ADR 0012.

Apart from `app.worker`, so a slow mail server never delays a reminder. It is the only
process that needs the mailbox password.
"""

import logging
import signal
import sys
import threading
import traceback
from functools import partial

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import get_session_opener
from app.modules.mail import service
from app.modules.mail.imap import open_inbox

logger = logging.getLogger(__name__)

CHECK_SECONDS = 300.0
# A server may block an account that keeps sending a wrong password.
REJECTED_SECONDS = 3600.0


def check_once(open_session: service.SessionOpener, settings: Settings) -> float:
    """Returns how long to wait. Never raises: the next check starts from the same place."""
    error: str | None = None
    try:
        with open_session() as db:
            service.erase_old_text(db)
            db.commit()
        error = service.check(
            open_session,
            partial(
                open_inbox,
                settings.mail_imap_host,
                settings.mail_imap_port,
                settings.mail_username,
                settings.mail_password,
            ),
            owner_email=settings.mail_user_email,
            account=f"{settings.mail_username}@{settings.mail_imap_host}",
        )
    except Exception as failure:
        # Never the message: it can quote an email, which is untrusted and private.
        trace = "".join(traceback.format_tb(failure.__traceback__))
        logger.error("Mail: check failed (%s)\n%s", type(failure).__name__, trace)
    return REJECTED_SECONDS if error == "auth" else CHECK_SECONDS


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    if not settings.mail_enabled:
        logger.error("Mail is not configured: set the MAIL_ variables (see .env.example)")
        return 2
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    logger.info("Mail worker started")
    while not stopping.is_set():
        stopping.wait(check_once(get_session_opener(), settings))
    logger.info("Mail worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
