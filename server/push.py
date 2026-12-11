"""Web Push (VAPID) for the PWA: alerts reach the phone even when the app is closed.

The server owns one P-256 VAPID key pair (created on first start in the data dir).
Browsers subscribe with the public key; the push service (FCM, Mozilla, Apple)
then accepts messages signed with the private key. Payloads are end-to-end
encrypted to the browser (RFC 8291), so the push service cannot read them.
"""
import base64
import json
import logging
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

log = logging.getLogger("winsight.push")


def load_or_create_vapid(path: Path) -> str:
    """Ensure the VAPID private key exists; return the public key (base64url, uncompressed point)."""
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
        log.warning("generated a new VAPID key at %s", path)
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    raw = key.public_key().public_bytes(serialization.Encoding.X962,
                                        serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def send_push(key_path: Path, subject: str, sub: dict, payload: dict) -> tuple[bool, str, bool]:
    """Send one push. Returns (ok, detail, gone); gone=True means delete the subscription."""
    from pywebpush import WebPushException, webpush
    try:
        webpush(subscription_info=sub, data=json.dumps(payload), vapid_private_key=str(key_path),
                vapid_claims={"sub": subject}, ttl=3600, timeout=10)
        return True, "sent", False
    except WebPushException as exc:
        code = getattr(exc.response, "status_code", None)
        return False, f"{code}: {str(exc)[:150]}", code in (404, 410)
    except Exception as exc:  # network errors, bad keys
        return False, str(exc)[:200], False
