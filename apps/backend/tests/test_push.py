"""Notifications with the app closed (ADR 0013). No test calls a push service."""

import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import cli
from app.ai import approvals
from app.ai.models import Approval
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.time import utcnow
from app.modules.auth.models import UserSession
from app.modules.auth.service import revoke_all_sessions
from app.modules.conversations import service as conversations
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.notifications.models import Notification
from app.modules.push import service as push
from app.modules.push import webpush
from app.modules.push.models import PushDevice
from app.modules.reminders import service as reminders
from app.modules.tasks import service as tasks
from app.modules.users.models import User
from app.modules.users.service import get_settings_for
from tests.conftest import login
from tests.test_ai_actions import act
from tests.test_reminders import work

PUSH = "/api/v1/push"
ADDRESS = "https://fcm.googleapis.com/fcm/send/abc:123"

# The example of RFC 8291, appendix A.
SERVER = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
BROWSER = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
SHARED = "BTBZMqHH6r4Tts7J_aSIgg"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
SENT = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
    "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
    "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)


def body(**changes: str) -> dict[str, str]:
    return {"endpoint": ADDRESS, "p256dh": BROWSER, "auth": SHARED, **changes}


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> str:
    value = webpush.new_private_key()
    monkeypatch.setenv("PUSH_PRIVATE_KEY", value)
    get_settings.cache_clear()
    return value


class Service:
    """Stands for the push services: keeps what it is sent and answers `status`."""

    def __init__(self) -> None:
        self.status = 201
        self.sent: list[tuple[str, str, int]] = []

    def send(
        self, endpoint: str, p256dh: str, auth: str, message: bytes, *, ttl: int, **_: Any
    ) -> int:
        self.sent.append((endpoint, message.decode(), ttl))
        return self.status


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> Service:
    fake = Service()
    monkeypatch.setattr(webpush, "send", fake.send)
    return fake


@pytest.fixture
def device(client: TestClient, csrf: str, key: str, db: Session) -> PushDevice:
    """The browser that `client` is signed in with, with notifications on."""
    res = client.put(f"{PUSH}/device", json=body(), headers={"X-CSRF-Token": csrf})
    assert res.status_code == 204, res.text
    return db.scalars(select(PushDevice)).one()


def devices(db: Session) -> list[PushDevice]:
    db.expire_all()
    return list(db.scalars(select(PushDevice)))


# --- the protocol ----------------------------------------------------------------------------


def test_it_encrypts_like_the_example_of_the_standard() -> None:
    message = b"When I grow up, I want to be a watermelon"
    sender = webpush.load_private(SERVER)
    made = webpush.encrypt(message, BROWSER, SHARED, sender, webpush.decode(SALT))
    assert webpush.encode(made) == SENT


def test_every_kind_has_the_same_length_and_no_two_messages_are_equal() -> None:
    def made(kind: str) -> bytes:
        sender = ec.generate_private_key(webpush.CURVE)
        return webpush.encrypt(kind.encode(), BROWSER, SHARED, sender, webpush.decode(SALT))

    assert len({len(made(kind)) for kind in push.KEPT}) == 1
    assert made("mail") != made("mail")


def test_what_leaves_is_signed_for_that_service_and_names_nobody(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    @contextmanager
    def stream(method: str, url: str, **options: Any) -> Iterator[httpx.Response]:
        calls.append((method, url, options))
        yield httpx.Response(201)

    monkeypatch.setattr(httpx, "stream", stream)
    now = datetime(2026, 12, 25, tzinfo=UTC)
    status = webpush.send(ADDRESS, BROWSER, SHARED, b"mail", private=key, ttl=60, now=now)
    assert status == 201

    [(method, url, options)] = calls
    assert (method, url) == ("POST", ADDRESS)
    assert options["timeout"] == webpush.TIMEOUT_SECONDS and "follow_redirects" not in options
    assert b"mail" not in options["content"]
    headers = options["headers"]
    assert headers["TTL"] == "60" and headers["Content-Encoding"] == "aes128gcm"

    scheme, token, public = headers["Authorization"].replace(",", "").split(" ")
    assert scheme == "vapid" and public == f"k={webpush.public_key(key)}"
    signed, _, signature = token.removeprefix("t=").rpartition(".")
    raw = webpush.decode(signature)
    webpush.load_public(webpush.public_key(key)).verify(  # raises if it does not match
        encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])),
        signed.encode(),
        ec.ECDSA(SHA256()),
    )
    assert json.loads(webpush.decode(signed.split(".")[1])) == {
        "aud": "https://fcm.googleapis.com",
        "exp": int((now + timedelta(hours=12)).timestamp()),
        "sub": webpush.CONTACT,
    }


def test_the_address_of_a_device_is_not_logged() -> None:
    root = logging.getLogger()
    before = root.handlers[:], root.level, logging.getLogger("httpx").level
    try:
        configure_logging("INFO")
        assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    finally:
        root.handlers[:], level, httpx_level = before
        root.setLevel(level)
        logging.getLogger("httpx").setLevel(httpx_level)


# --- the key ---------------------------------------------------------------------------------


def test_the_command_prints_a_key_that_the_settings_accept(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cli.main(["create-push-key"]) == 0
    made = capsys.readouterr().out.strip()
    monkeypatch.setenv("PUSH_PRIVATE_KEY", made)
    get_settings.cache_clear()
    assert get_settings().push_private_key == made
    assert made not in repr(get_settings())


def test_a_bad_key_stops_the_start_without_showing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUSH_PRIVATE_KEY", "not-the-right-length")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="create-push-key") as error:
        get_settings()
    assert "not-the-right-length" not in str(error.value)


def test_without_a_key_the_server_says_so_and_takes_no_device(
    client: TestClient, csrf: str, db: Session
) -> None:
    assert client.get(PUSH).json() == {"public_key": None}
    res = client.put(f"{PUSH}/device", json=body(), headers={"X-CSRF-Token": csrf})
    assert res.status_code == 409 and res.json()["error"]["code"] == "push_off"
    assert devices(db) == []


def test_only_the_public_half_leaves_the_server(client: TestClient, csrf: str, key: str) -> None:
    assert client.get(PUSH).json() == {"public_key": webpush.public_key(key)}
    assert webpush.public_key(SERVER) == (
        "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"
    )


# --- devices ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/a",
        "https://fcm.googleapis.com:8443/a",
        "https://fcm.googleapis.com@evil.example/a",
        "https://fcm.googleapis.com.evil.example/a",
        "https://evilfcm.googleapis.com/a",
        "https://evil.example/fcm.googleapis.com/a",
        "https://evil.example#.push.apple.com/a",
        "https://evil.example\\.push.apple.com/a",
        "https://127.0.0.1/a",
        "https://database:5432/a",
        "https://fcm.googleapis.com/a\nHost: evil.example",
        "https://fcm.googleapis.com/" + "a" * 2048,
    ],
)
def test_an_address_that_is_not_a_known_push_service_is_refused(
    client: TestClient, csrf: str, key: str, db: Session, endpoint: str
) -> None:
    headers = {"X-CSRF-Token": csrf}
    res = client.put(f"{PUSH}/device", json=body(endpoint=endpoint), headers=headers)
    assert res.status_code == 422 and devices(db) == []


@pytest.mark.parametrize(
    "endpoint",
    [
        ADDRESS,
        "https://updates.push.services.mozilla.com/wpush/v2/gAAA",
        "https://web.push.apple.com/QGuQyavXutnMH",
        "https://wns2-par02p.notify.windows.com/w/?token=BQYAAAB%2f",
    ],
)
def test_the_known_push_services_are_accepted(
    client: TestClient, csrf: str, key: str, db: Session, endpoint: str
) -> None:
    headers = {"X-CSRF-Token": csrf}
    res = client.put(f"{PUSH}/device", json=body(endpoint=endpoint), headers=headers)
    assert res.status_code == 204 and [d.endpoint for d in devices(db)] == [endpoint]


@pytest.mark.parametrize("change", [{"p256dh": "A" * 87}, {"p256dh": "x"}, {"auth": "x"}])
def test_a_device_nothing_can_be_encrypted_for_is_refused(
    client: TestClient, csrf: str, key: str, db: Session, change: dict[str, str]
) -> None:
    res = client.put(f"{PUSH}/device", json=body(**change), headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422 and devices(db) == []


def test_it_needs_a_session_and_csrf(client: TestClient, csrf: str, key: str) -> None:
    assert client.put(f"{PUSH}/device", json=body()).status_code == 403
    assert client.delete(f"{PUSH}/device").status_code == 403
    client.cookies.clear()
    assert client.get(PUSH).status_code == 401
    headers = {"X-CSRF-Token": csrf}
    assert client.put(f"{PUSH}/device", json=body(), headers=headers).status_code == 401


def test_a_browser_is_kept_once_and_a_new_address_replaces_the_old_one(
    client: TestClient, csrf: str, device: PushDevice, db: Session
) -> None:
    headers = {"X-CSRF-Token": csrf}
    first = device.id
    client.put(f"{PUSH}/device", json=body(), headers=headers)
    assert [d.id for d in devices(db)] == [first]  # jobs that wait still find it
    client.put(f"{PUSH}/device", json=body(endpoint=ADDRESS + "4"), headers=headers)
    assert [d.endpoint for d in devices(db)] == [ADDRESS + "4"]


def test_turning_it_off_signing_out_or_closing_every_session_deletes_the_device(
    client: TestClient, csrf: str, device: PushDevice, user: User, db: Session
) -> None:
    headers = {"X-CSRF-Token": csrf}
    assert client.delete(f"{PUSH}/device", headers=headers).status_code == 204
    assert devices(db) == []

    client.put(f"{PUSH}/device", json=body(), headers=headers)
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert devices(db) == []

    headers = {"X-CSRF-Token": login(client)}
    client.put(f"{PUSH}/device", json=body(), headers=headers)
    assert len(devices(db)) == 1
    revoke_all_sessions(db, user.id)
    assert devices(db) == []


def test_a_browser_that_signs_in_again_after_its_session_expired_keeps_one_device(
    client: TestClient, device: PushDevice, db: Session
) -> None:
    old = device.session_id
    client.cookies.clear()  # expired: nobody signed out
    headers = {"X-CSRF-Token": login(client)}
    client.put(f"{PUSH}/device", json=body(), headers=headers)
    [kept] = devices(db)
    assert kept.id == device.id and kept.session_id != old


# --- what is sent ----------------------------------------------------------------------------


def remind(db: Session, user: User, text: str = "Take the pills") -> None:
    reminders.create_reminder(db, user, text=text, remind_at=utcnow() - timedelta(seconds=1))


def test_a_due_reminder_reaches_every_device_of_its_owner_without_its_text(
    db: Session, user: User, other_user: User, device: PushDevice, service: Service
) -> None:
    for owner, address in ((user, ADDRESS + "/phone"), (other_user, ADDRESS + "/stranger")):
        session = UserSession(
            user_id=owner.id, token_hash=address, csrf_token="x", expires_at=utcnow()
        )
        db.add(session)
        db.flush()
        db.add(
            PushDevice(
                user_id=owner.id,
                session_id=session.id,
                endpoint=address,
                p256dh=BROWSER,
                auth=SHARED,
            )
        )
    remind(db, user)
    work(db)
    assert sorted(service.sent) == [
        (ADDRESS, "reminder", 86_400),
        (ADDRESS + "/phone", "reminder", 86_400),  # its session expired; nobody signed out
    ]
    pushed = db.scalars(select(Job.payload).where(Job.kind == push.JOB_KIND)).all()
    assert "pills" not in json.dumps(pushed)


def test_a_reminder_the_owner_set_is_not_held_by_quiet_hours(
    db: Session, user: User, device: PushDevice, service: Service
) -> None:
    settings = get_settings_for(db, user.id)
    now = utcnow()
    settings.quiet_start = (now - timedelta(hours=1)).time()
    settings.quiet_end = (now + timedelta(hours=1)).time()
    settings.timezone = "UTC"
    remind(db, user)
    work(db)
    assert [kind for _, kind, _ in service.sent] == ["reminder"]


def test_without_devices_nothing_is_sent_and_the_bell_still_has_it(
    db: Session, user: User, key: str, service: Service
) -> None:
    remind(db, user)
    work(db)
    assert service.sent == []
    assert db.scalars(select(Notification.text)).all() == ["Take the pills"]


@pytest.mark.parametrize("status", [404, 410])
def test_a_device_that_is_gone_is_deleted(
    db: Session, user: User, device: PushDevice, service: Service, status: int
) -> None:
    service.status = status
    remind(db, user)
    work(db)
    assert len(service.sent) == 1 and devices(db) == []


def test_a_refusal_is_tried_again_and_the_reminder_is_not_repeated(
    db: Session,
    user: User,
    device: PushDevice,
    service: Service,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service.status = 403
    remind(db, user)
    work(db)
    job = db.scalars(select(Job).where(Job.kind == push.JOB_KIND)).one()
    assert (job.status, job.attempts, job.last_error) == ("pending", 1, "PushRefusedError")
    assert "fcm.googleapis.com answered 403" in caplog.text and "abc:123" not in caplog.text

    service.status = 201
    job.run_at = utcnow()
    work(db)
    assert len(service.sent) == 2 and len(devices(db)) == 1
    assert len(db.scalars(select(Notification)).all()) == 1


def test_one_that_never_gets_through_is_told_in_the_bell_and_ends_there(
    db: Session, user: User, device: PushDevice, service: Service
) -> None:
    service.status = 403
    remind(db, user)
    work(db)
    job = db.scalars(select(Job).where(Job.kind == push.JOB_KIND)).one()
    job.run_at, job.max_attempts = utcnow(), 2
    work(db)
    assert db.scalars(select(Notification.kind)).all().count("job_failed") == 1
    assert len(service.sent) == 2


def test_a_job_for_the_device_of_someone_else_sends_nothing(
    db: Session, other_user: User, device: PushDevice, service: Service
) -> None:
    payload = {"device_id": str(device.id), "kind": "reminder"}
    push.deliver(db, Job(user_id=other_user.id, kind=push.JOB_KIND, payload=payload))
    assert service.sent == []


# --- approvals that wait ---------------------------------------------------------------------


@pytest.fixture
def proposed(db: Session, user: User, device: PushDevice) -> Approval:
    convo = conversations.create_conversation(db, user)
    task = tasks.create_task(db, user, title="Pay the rent")
    act(db, user, convo, "delete_task", {"id": str(task.id)})
    return db.scalars(select(Approval)).one()


def a_minute_later(db: Session) -> None:
    job = db.scalars(select(Job).where(Job.kind == approvals.JOB_KIND)).one()
    job.run_at = utcnow()
    work(db)


def test_an_approval_that_waits_is_announced_after_a_minute(
    db: Session, proposed: Approval, service: Service
) -> None:
    work(db)
    assert service.sent == []  # the owner may be looking at it
    a_minute_later(db)
    assert service.sent == [(ADDRESS, "approval", 900)]


@pytest.mark.parametrize("change", ["denied", "expired"])
def test_an_approval_that_no_longer_waits_is_not_announced(
    db: Session, proposed: Approval, service: Service, change: str
) -> None:
    if change == "denied":
        proposed.status = "denied"
    else:
        proposed.expires_at = utcnow()
    a_minute_later(db)
    assert service.sent == []


def test_a_deleted_approval_or_one_of_someone_else_is_not_announced(
    db: Session, other_user: User, proposed: Approval, service: Service
) -> None:
    for owner, approval_id in ((other_user.id, proposed.id), (proposed.user_id, uuid.uuid4())):
        payload = {"approval_id": str(approval_id)}
        approvals.announce_waiting(db, Job(user_id=owner, kind=approvals.JOB_KIND, payload=payload))
    work(db)
    assert service.sent == []


def test_the_windows_app_asks_which_ones_wait(
    db: Session, client: TestClient, proposed: Approval, other_user: User
) -> None:
    def waiting() -> list[str]:
        response = client.get("/api/v1/ai/approvals/waiting")
        assert response.status_code == 200
        ids: list[str] = response.json()["ids"]
        return ids

    session = db.scalars(select(UserSession)).one()
    before = session.last_seen_at = utcnow() - timedelta(hours=1)
    assert waiting() == []  # the owner may be looking at it
    proposed.created_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert waiting() == [str(proposed.id)]
    assert session.last_seen_at == before  # asking is not activity
    proposed.expires_at = utcnow()
    db.commit()
    assert waiting() == []
    proposed.expires_at, proposed.user_id = utcnow() + timedelta(minutes=5), other_user.id
    db.commit()
    assert waiting() == []
    client.cookies.clear()
    assert client.get("/api/v1/ai/approvals/waiting").status_code == 401


# --- problems --------------------------------------------------------------------------------


def test_a_job_that_is_given_up_reaches_the_devices(
    db: Session, user: User, device: PushDevice, service: Service
) -> None:
    broken = enqueue(db, user, kind=reminders.JOB_KIND)  # without a reminder it fails
    broken.max_attempts = 1
    work(db)
    assert [kind for _, kind, _ in service.sent] == ["problem"]
    assert db.scalars(select(Notification.kind)).all() == ["job_failed"]


def test_a_problem_waits_for_the_end_of_the_quiet_hours_and_the_bell_does_not(
    db: Session, user: User, device: PushDevice, service: Service
) -> None:
    settings, now = get_settings_for(db, user.id), utcnow()
    settings.timezone = "UTC"
    settings.quiet_start = (now - timedelta(hours=1)).time()
    settings.quiet_end = (now + timedelta(hours=1)).time()
    push.report_problem(db, user.id, kind="mail", text="Broken", link="/mail")
    work(db)
    assert service.sent == []
    assert db.scalars(select(Notification.link)).all() == ["/mail"]


def test_a_device_without_a_session_still_gets_notices_until_the_others_are_signed_out(
    db: Session, user: User, client: TestClient, csrf: str, device: PushDevice, service: Service
) -> None:
    """What the purge of an expired session leaves (its foreign key is SET NULL)."""
    device.session_id = None
    remind(db, user)
    work(db)
    assert [kind for _, kind, _ in service.sent] == ["reminder"]
    res = client.post("/api/v1/auth/sign-out-others", headers={"X-CSRF-Token": csrf})
    assert res.status_code == 204
    assert devices(db) == []
