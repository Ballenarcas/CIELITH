"""An SMTP server for the tests: enough to accept a message or fail at a chosen point."""

import base64
import socketserver
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import cast

from tests.fake_imap import PASSWORD, USERNAME

_LOGIN = base64.b64encode(f"\0{USERNAME}\0{PASSWORD}".encode()).decode()


@dataclass
class FakeOutbox:
    messages: list[bytes] = field(default_factory=list)
    recipients: list[str] = field(default_factory=list)
    # Where the next connection fails. "auth", "rcpt" and "data" answer with an error; "drop",
    # "garbage" and "quit" happen once the whole message has arrived.
    failing: str = ""
    # Seconds before it accepts a message.
    delay: float = 0
    port: int = 0


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    outbox: FakeOutbox


class _Handler(socketserver.StreamRequestHandler):
    def _say(self, line: str) -> None:
        self.wfile.write(f"{line}\r\n".encode())

    def handle(self) -> None:
        outbox = cast(_Server, self.server).outbox
        failing = outbox.failing
        self._say("220 ready")
        while line := self.rfile.readline().decode().strip():
            verb = line.split()[0].upper()
            if verb == "EHLO":
                self._say("250-fake\r\n250 AUTH PLAIN")
            elif verb == "AUTH":
                known = line == f"AUTH PLAIN {_LOGIN}" and failing != "auth"
                self._say("235 ok" if known else "535 secret words of the server")
            elif verb == "RCPT":
                outbox.recipients.append(line.partition(":")[2])
                self._say("550 no such user" if failing == "rcpt" else "250 ok")
            elif verb == "DATA":
                self._say("354 go on")
                raw = bytearray()
                while (part := self.rfile.readline()) != b".\r\n":
                    raw += part.removeprefix(b".")
                if failing == "data":
                    self._say("554 refused")
                    continue
                time.sleep(outbox.delay)
                outbox.messages.append(bytes(raw))
                if failing == "drop":
                    return
                self._say("what?" if failing == "garbage" else "250 accepted")
            elif verb == "QUIT":
                self._say("500 no" if failing == "quit" else "221 bye")
                return
            else:  # MAIL, RSET
                self._say("250 ok")


@contextmanager
def serve() -> Iterator[FakeOutbox]:
    with _Server(("127.0.0.1", 0), _Handler) as server:
        server.outbox = FakeOutbox(port=server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server.outbox
        finally:
            server.shutdown()
