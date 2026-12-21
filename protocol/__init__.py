"""Agent <-> cloud protocol shared by the agent and the server.

Two independent mechanisms protect the channel (on top of HTTPS):

1. Agent -> server requests are authenticated with HMAC-SHA256 using the
   per-device secret issued at enrollment:
       X-Device-Id, X-Timestamp, X-Signature = HMAC(secret, METHOD\\nPATH\\nTS\\nSHA256(body))
   The server rejects stale timestamps (replay window).

2. Server -> agent commands are signed with the server's Ed25519 private key.
   The agent pins the public key at enrollment, so even someone holding the
   device secret cannot forge a command. The agent additionally checks expiry,
   single use (nonce) and its own local allowlist before acting.
"""
import base64
import hashlib
import hmac
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption, PrivateFormat,
                                                          PublicFormat, load_pem_private_key,
                                                          load_pem_public_key)

REPLAY_WINDOW_S = 300
# close_tab / discard_tab act on one browser tab through the WinSight browser extension.
ALLOWED_ACTIONS = ("suspend", "resume", "lower_priority", "terminate", "close_tab", "discard_tab")
TAB_ACTIONS = ("close_tab", "discard_tab")


# ------------------------------------------------------------ requests -----
def request_signature(secret: str, method: str, path: str, ts: str, body: bytes) -> str:
    msg = f"{method.upper()}\n{path}\n{ts}\n{hashlib.sha256(body).hexdigest()}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def sign_request_headers(device_id: str, secret: str, method: str, path: str, body: bytes) -> dict:
    ts = str(int(time.time()))
    return {"X-Device-Id": device_id, "X-Timestamp": ts,
            "X-Signature": request_signature(secret, method, path, ts, body)}


def verify_request(secret: str, method: str, path: str, ts: str, body: bytes, signature: str,
                   now: float | None = None) -> bool:
    try:
        if abs((now or time.time()) - int(ts)) > REPLAY_WINDOW_S:
            return False
    except ValueError:
        return False
    expected = request_signature(secret, method, path, ts, body)
    return hmac.compare_digest(expected, signature or "")


# ------------------------------------------------------------ commands -----
def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def sign_command(private_key: Ed25519PrivateKey, payload: dict) -> str:
    return base64.b64encode(private_key.sign(canonical(payload))).decode()


def verify_command(public_key: Ed25519PublicKey, payload: dict, signature: str) -> bool:
    try:
        public_key.verify(base64.b64decode(signature), canonical(payload))
        return True
    except (InvalidSignature, ValueError):
        return False


def new_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def private_key_pem(key: Ed25519PrivateKey) -> bytes:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def public_key_pem(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    pub = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return pub.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


def load_private_key(pem: bytes) -> Ed25519PrivateKey:
    return load_pem_private_key(pem, password=None)


def load_public_key(pem: str) -> Ed25519PublicKey:
    return load_pem_public_key(pem.encode())
