import time
from email.message import EmailMessage

import pytest

from app.modules.mail.parsing import HEADER_MAX_CHARS, TEXT_MAX_CHARS, parse


def raw(headers: str = "", body: str = "Hello") -> bytes:
    return f"{headers.strip()}\n\n{body}".encode()


def test_reads_an_ordinary_email() -> None:
    message = EmailMessage()
    message["From"] = "Ana Pérez <ana@example.com>"
    message["Reply-To"] = "office@example.com"
    message["Subject"] = "Reunión del martes"
    message["Message-ID"] = "<2@example.com>"
    message["References"] = "<0@example.com> <1@example.com>"
    message.set_content("¿Te va bien a las 10?\n")
    message.add_alternative("<p>HTML version</p>", subtype="html")
    message.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="acta.pdf")
    email = parse(message.as_bytes())
    assert (email.from_name, email.from_address) == ("Ana Pérez", "ana@example.com")
    assert email.reply_to == "office@example.com"
    assert email.subject == "Reunión del martes"
    assert email.message_id == "<2@example.com>"
    assert email.reference_ids == "<0@example.com> <1@example.com>"
    assert email.text == "¿Te va bien a las 10?"
    assert email.attachments == ("acta.pdf",)
    assert not email.truncated and not email.bulk


def test_html_becomes_text_and_nothing_in_it_is_loaded() -> None:
    html = (
        "<html><head><title>T</title><style>p{color:red}</style></head><body>"
        "<p>Hi&nbsp;<b>you</b></p><script>steal()</script>"
        '<img src="https://track.test/x.png"><p>See <a href="https://evil.test">here</a></p>'
        '<div style="display:none">hidden order</div></body></html>'
    )
    email = parse(raw("From: a@b.test\nContent-Type: text/html", html))
    # Hidden text stays visible: the owner must see what a model would read.
    assert email.text.split("\n") == ["Hi you", "", "See here", "", "hidden order"]


@pytest.mark.parametrize("start", ["<!DOCTYPE html>\n<html>", "\ufeff\n <HTML lang='es'>"])
def test_a_page_sent_as_plain_text_is_read_as_html(start: str) -> None:
    page = f"{start}<head><style>p {{ margin: 0 }}</style></head><body><p>Hello</p></body></html>"
    assert parse(raw("From: a@b.test\nContent-Type: text/plain", page)).text == "Hello"
    message = EmailMessage()
    message.set_content(f"{start}<body><img src='https://a.test/x.png'></body></html>")
    message.add_alternative("<p>The real text</p>", subtype="html")
    assert parse(message.as_bytes()).text == "The real text"


def test_plain_text_that_mentions_tags_stays_as_it_is() -> None:
    for text in ("Use <html> first\n\nand <b>then</b> this", "<b>Hi</b>\nyou", "<htmlx>\na"):
        assert parse(raw("From: a@b.test", text)).text == text


def test_an_empty_plain_part_does_not_hide_the_html() -> None:
    message = EmailMessage()
    message.set_content("  \n")
    message.add_alternative("<p>The real text</p>", subtype="html")
    assert parse(message.as_bytes()).text == "The real text"


def test_the_address_is_the_real_one_not_one_written_in_the_name() -> None:
    encoded = parse(
        raw("From: =?utf-8?q?boss=40work=2Etest_=3Cboss=40work=2Etest=3E?= <x@evil.test>")
    )
    assert encoded.from_address == "x@evil.test"
    quoted = parse(raw('From: "boss@work.test" <x@evil.test>'))
    assert (quoted.from_name, quoted.from_address) == ("boss@work.test", "x@evil.test")


def test_invisible_and_control_characters_are_removed() -> None:
    email = parse(
        raw(
            "From: a@b.test\nSubject: in\u202evoice\nContent-Type: text/plain; charset=utf-8",
            "one\x00two\u200b\U000e0041three\r\nfour \t \n\n\n\n\nfive",
        )
    )
    assert email.text == "onetwothree\nfour\n\nfive"
    assert "\u202e" not in email.subject


@pytest.mark.parametrize(
    "headers",
    [
        "From: a@b.test\nList-Unsubscribe: <https://b.test>",
        "From: a@b.test\nList-Id: <news.b.test>",
        "From: a@b.test\nPrecedence: Bulk",
        "From: a@b.test\nAuto-Submitted: auto-generated",
        "From: No-Reply <no-reply@b.test>",
        "From: noreply@b.test",
        "From: MAILER-DAEMON@b.test",
    ],
)
def test_newsletters_and_automatic_notices_are_bulk(headers: str) -> None:
    assert parse(raw(headers)).bulk


@pytest.mark.parametrize("sender", ["ana@b.test", "noreplyan@b.test", "nora@no-reply.test"])
def test_people_are_not_bulk(sender: str) -> None:
    assert not parse(raw(f"From: {sender}\nAuto-Submitted: no")).bulk


def test_everything_is_bounded() -> None:
    long = parse(raw(f"From: a@b.test\nSubject: {'s' * 9000}", "x" * (TEXT_MAX_CHARS + 1)))
    assert len(long.text) == TEXT_MAX_CHARS and long.truncated
    assert len(long.subject) == HEADER_MAX_CHARS
    part = "--b\nContent-Disposition: attachment; filename=f\n\nx\n"
    many = parse(raw("Content-Type: multipart/mixed; boundary=b", part * 60 + "--b--"))
    assert len(many.attachments) == 50 and many.truncated
    assert parse(raw("From: a@b.test"), truncated=True).truncated


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xfe\x00garbage",
        b"From: <<>>,;@\nSubject: =?x?q?=ff?=\n\n\xff",
        b"From: \xff\xfe <a@b.test>\n\nx",
        b"Content-Type: text/plain; charset=nope\n\nHello",
        b"Content-Type: multipart/mixed\n\nno boundary",
        b"Content-Type: text/plain\nContent-Transfer-Encoding: base64\n\n!!!",
        b"".join(
            b"Content-Type: multipart/mixed; boundary=b%d\n\n--b%d\n" % (i, i) for i in range(3000)
        ),
    ],
)
def test_malformed_email_never_raises_and_can_be_stored(data: bytes) -> None:
    email = parse(data)
    for value in (email.from_name, email.from_address, email.subject, email.text):
        assert "\x00" not in value
        value.encode("utf-8")


@pytest.mark.parametrize(
    "data",
    [
        b"From: " + b"a@b.c," * 150_000 + b"\n\nx",
        b"Subject: " + b"=?utf-8?q?a?= " * 60_000 + b"\n\nx",
        b"Content-Type: text/plain;" + b" a=b;" * 150_000 + b"\n\nx",
        b"From: a@b.test\n\n" + b" " * 900_000 + b"x",
        b"Content-Type: text/html\n\n" + b"<" * 900_000,
    ],
    ids=["addresses", "encoded-words", "parameters", "spaces", "tags"],
)
def test_an_email_made_to_be_slow_is_not(data: bytes) -> None:
    started = time.monotonic()
    parse(data)
    # Without the limits these take minutes; with them, less than two seconds.
    assert time.monotonic() - started < 15
