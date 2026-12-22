"""Write a reply and hand it to the mail server, once. Standard library only."""

import re
import smtplib
import ssl
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import EmailPolicy
from email.utils import format_datetime
from typing import Literal

TIMEOUT_SECONDS = 30.0
# On this port the connection starts encrypted; on any other, STARTTLS is required.
TLS_PORT = 465

_MESSAGE_ID = re.compile(r"<[!-;=?-~]{1,900}>")
# Plain ASCII, so a letter that only looks like another cannot hide where a reply goes.
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


class NotSentError(Exception):
    """The message was certainly not sent. It never carries the server's words."""

    def __init__(self, kind: Literal["auth", "connection", "rejected"]) -> None:
        super().__init__(kind)
        self.kind = kind


class UnknownOutcomeError(Exception):
    """The connection failed when the server could already have accepted the message."""


class _Policy(EmailPolicy):
    def fold_binary(self, name: str, value: str) -> bytes:
        if name in ("In-Reply-To", "References"):
            # The email package encodes long identifiers, and then no program finds the thread.
            return f"{name}: {'\r\n '.join(value.split())}\r\n".encode("ascii")
        return super().fold_binary(name, value)


def is_address(text: str) -> bool:
    return len(text) <= 254 and _ADDRESS.fullmatch(text) is not None


def compose(
    *,
    sender: str,
    sender_name: str,
    recipient: str,
    subject: str,
    text: str,
    message_id: str,
    date: datetime,
    answered: Sequence[str],
) -> EmailMessage:
    """`answered`: the identifiers of the thread, the email being answered last."""
    message = EmailMessage(policy=_Policy(linesep="\r\n"))
    message["From"] = Address(sender_name, addr_spec=sender)
    message["To"] = Address(addr_spec=recipient)
    message["Subject"] = subject
    message["Date"] = format_datetime(date)
    message["Message-ID"] = message_id
    ids = [found for found in answered if _MESSAGE_ID.fullmatch(found)]
    if ids:
        message["In-Reply-To"] = ids[-1]
        message["References"] = " ".join(ids)
    message.set_content(text)
    return message


def send(host: str, port: int, username: str, password: str, message: EmailMessage) -> None:
    """Returns once the server accepted it. Raises NotSentError or UnknownOutcomeError."""
    context = ssl.create_default_context()
    connection: smtplib.SMTP
    try:
        if port == TLS_PORT:
            connection = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            connection = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
    except (smtplib.SMTPException, OSError, ValueError):
        raise NotSentError("connection") from None
    try:
        try:
            if port != TLS_PORT:
                connection.starttls(context=context)  # raises if the server does not offer it
            connection.login(username, password)
        except (smtplib.SMTPAuthenticationError, UnicodeError):
            raise NotSentError("auth") from None
        except (smtplib.SMTPException, OSError, ValueError):
            raise NotSentError("connection") from None
        try:
            connection.send_message(message)
        except smtplib.SMTPRecipientsRefused:
            raise NotSentError("rejected") from None
        except smtplib.SMTPResponseException as error:
            if error.smtp_code >= 400:
                raise NotSentError("rejected") from None
            raise UnknownOutcomeError from None  # an answer that makes no sense
        except (smtplib.SMTPException, OSError):
            raise UnknownOutcomeError from None
        with suppress(smtplib.SMTPException, OSError):
            connection.quit()  # it was accepted: saying goodbye cannot change that
    finally:
        connection.close()
