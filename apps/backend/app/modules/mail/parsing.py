"""Turn a raw email into plain, bounded text. Standard library only.

Everything here comes from strangers, so nothing is trusted to be well formed, no link or
image is followed and no attachment is opened.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Any, cast

TEXT_MAX_CHARS = 20_000
HEADER_MAX_CHARS = 1_000
# References may be long, and cutting it only shortens the thread.
REFERENCES_MAX_CHARS = 4_000
ATTACHMENTS_MAX = 50
# The email package takes minutes on a huge header, and one message must not stop the rest.
_RAW_HEADER_MAX_CHARS = 5_000
_HTML_MAX_CHARS = 300_000

# Control characters (PostgreSQL refuses NUL), and invisible ones that reorder text or hide
# words from the reader but not from a model.
_INVISIBLE = dict.fromkeys(
    [
        *range(0x00, 0x09),
        *range(0x0B, 0x20),
        *range(0x7F, 0xA0),
        *(0x200B, 0x200E, 0x200F),
        *range(0x202A, 0x202F),
        0x2060,
        *range(0x2066, 0x206A),
        0xFEFF,
        *range(0xE0000, 0xE0080),
    ]
)
# Some programs send a whole page and call it plain text.
_HTML_PAGE = re.compile(r"[\s\ufeff]*<(?:!doctype\s+html|html)\b", re.IGNORECASE)
_AUTOMATIC_SENDER = re.compile(
    r"^(?:no-?_?reply|do-?_?not-?_?reply|mailer-daemon|postmaster|bounces?)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class ParsedEmail:
    from_name: str = ""
    from_address: str = ""
    reply_to: str | None = None
    subject: str = ""
    message_id: str = ""
    reference_ids: str = ""
    text: str = ""
    truncated: bool = False
    attachments: tuple[str, ...] = ()
    bulk: bool = False


class _BoundedHeaders(policy.EmailPolicy):
    """Every header is cut before it is interpreted, also those of the parts."""

    def header_source_parse(self, sourcelines: list[str]) -> tuple[str, str]:
        name, value = super().header_source_parse(sourcelines)
        return name, value[:_RAW_HEADER_MAX_CHARS]


def clean(text: str) -> str:
    """Text that can be stored and shows all it says."""
    # Undecodable bytes arrive as surrogates, which cannot be stored.
    text = text.encode("utf-8", "replace").decode("utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_INVISIBLE)


def one_line(text: str, limit: int = HEADER_MAX_CHARS) -> str:
    return " ".join(clean(text.replace("\r", " ").replace("\n", " ")).split())[:limit]


def _attempt[T](read: Callable[[], T], default: T) -> T:
    """The email package raises many kinds of errors on malformed input."""
    try:
        return read()
    except Exception:
        return default


def _header(message: EmailMessage, name: str, limit: int = HEADER_MAX_CHARS) -> str:
    return one_line(_attempt(lambda: str(message.get(name, "")), ""), limit)


def _address(message: EmailMessage, name: str) -> tuple[str, str]:
    """The first display name and address.

    From the parsed header, never from its decoded text: an encoded name can contain
    something that looks like another address.
    """

    def read() -> tuple[str, str]:
        first = cast(Any, message[name]).addresses[0]
        return one_line(first.display_name), one_line(first.addr_spec)

    return _attempt(read, ("", ""))


class _Text(HTMLParser):
    """The words of an HTML email. Text hidden with styles is kept: the owner should see it."""

    _SKIPPED = frozenset({"script", "style", "title", "template"})
    _BLOCKS = frozenset({"p", "div", "br", "tr", "li", "table", "blockquote", "hr"}) | {
        f"h{level}" for level in range(1, 7)
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self._skipping = 0  # whatever was left open before it
        elif tag in self._SKIPPED:
            self._skipping += 1
        elif tag in self._BLOCKS:
            self.pieces.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIPPED and self._skipping:
            self._skipping -= 1
        elif tag in self._BLOCKS:
            self.pieces.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.pieces.append(re.sub(r"\s+", " ", data))


def _from_html(html: str) -> str:
    parser = _Text()
    parser.feed(html[:_HTML_MAX_CHARS])
    parser.close()
    return "".join(parser.pieces)


def _body(message: EmailMessage) -> str:
    for kind in ("plain", "html"):
        part = message.get_body((kind,))
        if part is None:
            continue
        raw = cast(bytes, part.get_payload(decode=True) or b"")
        try:
            text = raw.decode(part.get_content_charset() or "utf-8", "replace")
        except LookupError:  # an unknown charset
            text = raw.decode("utf-8", "replace")
        text = clean(_from_html(text) if kind == "html" or _HTML_PAGE.match(text) else text)
        # Line by line: a pattern for trailing spaces would be quadratic on a long run of them.
        text = "\n".join(line.rstrip() for line in text.split("\n"))
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if text:  # some programs send an empty plain part next to the HTML
            return text
    return ""


def _attachments(message: EmailMessage) -> list[str]:
    names = []
    for part in message.walk():
        name = part.get_filename()
        # An image with a Content-ID is part of the design, not a file someone attached.
        if part.get_content_disposition() == "attachment" or (name and "content-id" not in part):
            names.append(one_line(name or "(unnamed)", 255))
    return names


def _is_bulk(message: EmailMessage, sender: str) -> bool:
    return (
        "list-unsubscribe" in message
        or "list-id" in message
        or _header(message, "precedence").lower() in ("bulk", "list", "junk")
        or _header(message, "auto-submitted").lower() not in ("", "no")
        or _AUTOMATIC_SENDER.match(sender) is not None
    )


def parse(raw: bytes, *, truncated: bool = False) -> ParsedEmail:
    """Never raises: what cannot be read is left empty."""
    message = _attempt(
        lambda: cast(EmailMessage, message_from_bytes(raw, policy=_BoundedHeaders())),
        EmailMessage(),
    )
    name, address = _address(message, "from")
    text = _attempt(lambda: _body(message), "")
    files: list[str] = _attempt(lambda: _attachments(message), [])
    return ParsedEmail(
        from_name=name,
        from_address=address,
        reply_to=_address(message, "reply-to")[1] or None,
        subject=_header(message, "subject"),
        message_id=_header(message, "message-id"),
        reference_ids=_header(message, "references", REFERENCES_MAX_CHARS),
        text=text[:TEXT_MAX_CHARS],
        truncated=truncated or len(text) > TEXT_MAX_CHARS or len(files) > ATTACHMENTS_MAX,
        attachments=tuple(files[:ATTACHMENTS_MAX]),
        bulk=_attempt(lambda: _is_bulk(message, address), False),
    )
