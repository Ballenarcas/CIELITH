"""An IMAP server for the tests: enough of the protocol to read an inbox, over a real socket."""

import re
import socketserver
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import cast

USERNAME = "owner@mail.test"
PASSWORD = "app password"
RECEIVED = datetime(2026, 12, 1, 9, tzinfo=UTC)


@dataclass
class FakeInbox:
    messages: dict[int, bytes] = field(default_factory=dict)
    # When each was received; `RECEIVED` if it is not here.
    received: dict[int, datetime] = field(default_factory=dict)
    uid_validity: int = 1
    # The next FETCH of this message fails: "NO" answers so, "drop" closes the connection.
    failing: dict[int, str] = field(default_factory=dict)
    search_fails: bool = False
    commands: list[str] = field(default_factory=list)
    port: int = 0

    def add(self, raw: bytes) -> int:
        uid = max(self.messages, default=0) + 1
        self.messages[uid] = raw
        return uid


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    inbox: FakeInbox

    def handle_error(self, request: object, client_address: object) -> None:
        """Quiet: some tests leave without saying goodbye."""


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        inbox = cast(_Server, self.server).inbox
        self.wfile.write(b"* OK ready\r\n")
        while line := self.rfile.readline().decode().strip():
            tag, _, command = line.partition(" ")
            inbox.commands.append(command.partition('"')[0].strip())
            reply = self._answer(inbox, command)
            if reply is None:
                return
            self.wfile.write(f"{tag} {reply}\r\n".encode())

    def _answer(self, inbox: FakeInbox, command: str) -> str | None:
        if command == "CAPABILITY":
            self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
        elif command.startswith("LOGIN"):
            if command != f'LOGIN {USERNAME} "{PASSWORD}"':
                return "NO [AUTHENTICATIONFAILED] secret words of the server"
        elif command == "EXAMINE INBOX":
            following = max(inbox.messages, default=0) + 1
            self.wfile.write(
                f"* {len(inbox.messages)} EXISTS\r\n"
                f"* OK [UIDVALIDITY {inbox.uid_validity}] ok\r\n"
                f"* OK [UIDNEXT {following}] ok\r\n".encode()
            )
            return "OK [READ-ONLY] done"
        elif command.startswith("UID SEARCH") and inbox.search_fails:
            return "NO try later"
        elif match := re.fullmatch(r"UID SEARCH UID (\d+):\*", command):
            # Like a real server: `*` is the last message, and the range works both ways.
            last = max(inbox.messages, default=0)
            low, high = sorted((int(match[1]), last))
            found = " ".join(str(uid) for uid in inbox.messages if low <= uid <= high)
            self.wfile.write(f"* SEARCH {found}\r\n".encode())
        elif match := re.fullmatch(r"UID SEARCH SINCE (\S+)", command):
            day = datetime.strptime(match[1], "%d-%b-%Y").date()
            since = [u for u in inbox.messages if inbox.received.get(u, RECEIVED).date() >= day]
            self.wfile.write(f"* SEARCH {' '.join(map(str, since))}\r\n".encode())
        elif match := re.fullmatch(
            r"UID FETCH (\d+) \(INTERNALDATE BODY\.PEEK\[\]<0\.(\d+)>\)", command
        ):
            uid = int(match[1])
            failure = inbox.failing.pop(uid, None)
            if failure is not None:
                return None if failure == "drop" else "NO try later"
            if uid in inbox.messages:
                raw = inbox.messages[uid][: int(match[2])]
                received = inbox.received.get(uid, RECEIVED)
                self.wfile.write(
                    f'* 1 FETCH (UID {uid} INTERNALDATE "{received:%d-%b-%Y %H:%M:%S %z}" '
                    f"BODY[]<0> {{{len(raw)}}}\r\n".encode()
                    + raw
                    + b")\r\n"
                )
        elif command == "LOGOUT":
            self.wfile.write(b"* BYE\r\n")
        else:
            return "BAD unexpected command"
        return "OK done"


@contextmanager
def serve() -> Iterator[FakeInbox]:
    with _Server(("127.0.0.1", 0), _Handler) as server:
        server.inbox = FakeInbox(port=server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server.inbox
        finally:
            server.shutdown()
