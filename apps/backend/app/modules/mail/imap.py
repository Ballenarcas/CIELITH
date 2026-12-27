"""Read an inbox over IMAP without changing it. Standard library only.

The inbox is opened with EXAMINE and messages are read with BODY.PEEK, so nothing is marked
as read. There is no command here that moves, marks or deletes.
"""

import imaplib
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Literal, NamedTuple

from app.core.time import utcnow

TIMEOUT_SECONDS = 30.0
# Enough for the text and the first attachments' names; the rest is never downloaded.
MESSAGE_MAX_BYTES = 1_000_000

_INTERNAL_DATE = re.compile(rb'INTERNALDATE "([^"]+)"')


class MailError(Exception):
    """The inbox could not be read. It never carries the server's words or the password."""

    def __init__(self, kind: Literal["auth", "connection"]) -> None:
        super().__init__(kind)
        self.kind = kind


class Fetched(NamedTuple):
    raw: bytes
    received_at: datetime
    truncated: bool


class Inbox:
    def __init__(self, connection: imaplib.IMAP4) -> None:
        self._connection = connection
        status, _ = connection.select("INBOX", readonly=True)
        validity = self._number("UIDVALIDITY")
        if status != "OK" or validity is None:
            raise MailError("connection")
        self.uid_validity = validity
        following = self._number("UIDNEXT")
        self.last_uid = max(self.new_uids(0), default=0) if following is None else following - 1

    def _number(self, name: str) -> int | None:
        value = self._connection.response(name)[1][0]
        return int(value) if value else None

    def _search(self, what: str) -> list[int]:
        status, data = self._connection.uid("SEARCH", what)
        if status != "OK":  # not the same as finding nothing
            raise MailError("connection")
        return sorted(map(int, (data[0] or b"").split()))

    def new_uids(self, after: int) -> list[int]:
        # `n:*` always includes the last message, even if its number is below n.
        return [uid for uid in self._search(f"UID {after + 1}:*") if uid > after]

    def uids_since(self, day: date) -> list[int]:
        """Those the server received on that day or later."""
        return self._search(f"SINCE {day:%d-%b-%Y}")

    def fetch(self, uid: int) -> Fetched | None:
        """None if the message is no longer there."""
        status, data = self._connection.uid(
            "FETCH", str(uid), f"(INTERNALDATE BODY.PEEK[]<0.{MESSAGE_MAX_BYTES}>)"
        )
        if status != "OK":  # a message that is gone answers OK: this one must be tried again
            raise MailError("connection")
        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
        if raw is None:
            return None
        rest = b" ".join(item[0] if isinstance(item, tuple) else item for item in data if item)
        return Fetched(raw, _received_at(rest), len(raw) >= MESSAGE_MAX_BYTES)


def _received_at(answer: bytes) -> datetime:
    match = _INTERNAL_DATE.search(answer)
    try:
        text = match[1].decode("ascii").strip() if match else ""
        return datetime.strptime(text, "%d-%b-%Y %H:%M:%S %z").astimezone(UTC)
    except (ValueError, OverflowError):
        return utcnow()


@contextmanager
def open_inbox(host: str, port: int, username: str, password: str) -> Iterator[Inbox]:
    """Raises only MailError, also for what fails while it is open."""
    try:
        with imaplib.IMAP4_SSL(
            host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SECONDS
        ) as connection:
            try:
                connection.login(username, password)
            except imaplib.IMAP4.abort:  # the connection dropped: not about the password
                raise
            except (imaplib.IMAP4.error, UnicodeError):
                raise MailError("auth") from None
            yield Inbox(connection)
    except (imaplib.IMAP4.error, OSError, ValueError):
        raise MailError("connection") from None
