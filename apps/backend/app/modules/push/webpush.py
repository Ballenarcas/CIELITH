"""Web Push, as push services and browsers expect it.

The message is encrypted for one browser (RFC 8291 and 8188), so the push service in the middle
cannot read it, and signed with the server's key (VAPID, RFC 8292), so only this server can
send to that browser.
"""

import json
import os
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timedelta

import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

CURVE = ec.SECP256R1()
TIMEOUT_SECONDS = 10.0
# Push services want someone to write to. This says which software it is, not who runs it.
CONTACT = "https://github.com/Ballenarcas/CIELITH"


def encode(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_private_key() -> str:
    return encode(ec.generate_private_key(CURVE).private_numbers().private_value.to_bytes(32))


def load_private(text: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(decode(text)), CURVE)


def load_public(text: str) -> ec.EllipticCurvePublicKey:
    """ValueError if it is not a point of the curve."""
    return ec.EllipticCurvePublicKey.from_encoded_point(CURVE, decode(text))


def _public_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def public_key(private: str) -> str:
    return encode(_public_bytes(load_private(private)))


def encrypt(
    message: bytes, p256dh: str, auth: str, sender: ec.EllipticCurvePrivateKey, salt: bytes
) -> bytes:
    """`sender` and `salt` must be new for each message."""

    def derive(length: int, salt: bytes, info: bytes, secret: bytes) -> bytes:
        return HKDF(algorithm=SHA256(), length=length, salt=salt, info=info).derive(secret)

    ours = _public_bytes(sender)
    shared = sender.exchange(ec.ECDH(), load_public(p256dh))
    secret = derive(32, decode(auth), b"WebPush: info\0" + decode(p256dh) + ours, shared)
    key = derive(16, salt, b"Content-Encoding: aes128gcm\0", secret)
    nonce = derive(12, salt, b"Content-Encoding: nonce\0", secret)
    # The same length for every kind, or the push service could tell them apart.
    padded = (message + b"\2").ljust(32, b"\0")
    header = salt + (4096).to_bytes(4) + bytes([len(ours)]) + ours
    return header + AESGCM(key).encrypt(nonce, padded, None)


def authorization(endpoint: str, private: str, now: datetime) -> str:
    """Proof, for one push service and some hours, that this server sends the message."""
    url = httpx.URL(endpoint)
    claims = {
        "aud": f"{url.scheme}://{url.host}",
        "exp": int((now + timedelta(hours=12)).timestamp()),
        "sub": CONTACT,
    }
    parts = ({"typ": "JWT", "alg": "ES256"}, claims)
    signed = ".".join(encode(json.dumps(part).encode()) for part in parts)
    r, s = decode_dss_signature(load_private(private).sign(signed.encode(), ec.ECDSA(SHA256())))
    signature = encode(r.to_bytes(32) + s.to_bytes(32))
    return f"vapid t={signed}.{signature}, k={public_key(private)}"


def send(
    endpoint: str, p256dh: str, auth: str, message: bytes, *, private: str, ttl: int, now: datetime
) -> int:
    """The status the push service answers. It keeps the message `ttl` seconds for the device."""
    body = encrypt(message, p256dh, auth, ec.generate_private_key(CURVE), os.urandom(16))
    headers = {
        "Authorization": authorization(endpoint, private, now),
        "Content-Encoding": "aes128gcm",
        "TTL": str(ttl),
        "Urgency": "high",
    }
    # Redirects are not followed and the answer is not read: only its status matters.
    with httpx.stream(
        "POST", endpoint, content=body, headers=headers, timeout=TIMEOUT_SECONDS
    ) as response:
        return response.status_code
