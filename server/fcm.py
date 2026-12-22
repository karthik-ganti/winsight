"""Firebase Cloud Messaging (HTTP v1) for the WinSight Android app.

The server signs a short-lived JWT with the Firebase service-account key, swaps it
for an OAuth access token (cached ~55 min), and posts one message per phone token.

Unlike Web Push, FCM messages are not end-to-end encrypted: Google can read them.
So a message carries only the headline (what happened, on which PC, likely cause),
never process names, evidence or recommendations; the app loads those from this
server when the notification is opened.
"""
import json
import logging
import threading
import time
from pathlib import Path

import jwt
import requests

log = logging.getLogger("winsight.fcm")

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class FcmSender:
    """Callable: sender(token, title, body, data) -> (ok, detail, gone)."""

    def __init__(self, key_path: Path):
        info = json.loads(Path(key_path).read_text())
        self.project_id = info["project_id"]
        self.client_email = info["client_email"]
        self.private_key = info["private_key"]
        self.token_uri = info.get("token_uri") or TOKEN_URL
        self._access: tuple[str, float] | None = None
        self._lock = threading.Lock()

    def access_token(self) -> str:
        with self._lock:
            if self._access and self._access[1] > time.time() + 60:
                return self._access[0]
            now = int(time.time())
            assertion = jwt.encode({"iss": self.client_email, "scope": SCOPE, "aud": self.token_uri,
                                    "iat": now, "exp": now + 3600}, self.private_key, algorithm="RS256")
            r = requests.post(self.token_uri, timeout=15, data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
            r.raise_for_status()
            body = r.json()
            self._access = (body["access_token"], time.time() + int(body.get("expires_in", 3600)))
            return self._access[0]

    def __call__(self, token: str, title: str, body: str, data: dict) -> tuple[bool, str, bool]:
        try:
            access = self.access_token()
        except (requests.RequestException, KeyError, ValueError) as exc:
            return False, f"auth: {str(exc)[:180]}", False
        msg = {"message": {
            "token": token,
            "notification": {"title": title, "body": body},
            "data": {k: str(v) for k, v in data.items()},
            "android": {"priority": "high", "notification": {
                "channel_id": "incidents", "tag": data.get("incident_id", "")}},
        }}
        try:
            r = requests.post(f"https://fcm.googleapis.com/v1/projects/{self.project_id}/messages:send",
                              json=msg, headers={"Authorization": f"Bearer {access}"}, timeout=15)
        except requests.RequestException as exc:
            return False, str(exc)[:200], False
        if r.ok:
            return True, "sent", False
        # UNREGISTERED (404) = app uninstalled or token rotated; INVALID_ARGUMENT on the token = never valid
        gone = r.status_code == 404 or "UNREGISTERED" in r.text or (
            r.status_code == 400 and "registration token" in r.text.lower())
        return False, f"{r.status_code}: {r.text[:150]}", gone


def load_sender(key_path: Path):
    """The FCM sender, or None when the server has no Firebase key (app push disabled)."""
    if not key_path.is_file():
        return None
    try:
        return FcmSender(key_path)
    except (OSError, ValueError, KeyError) as exc:
        log.warning("Firebase key at %s is unusable: %s", key_path, exc)
        return None
