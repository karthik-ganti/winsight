"""Authentication: user passwords + JWT, device HMAC requests, login throttling."""
import time
from collections import defaultdict, deque

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from protocol import verify_request

from .models import Device, User

bearer = HTTPBearer(auto_error=False)


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt()).decode()


def check_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


def make_token(user_id: str, secret: str, hours: int) -> str:
    now = int(time.time())
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + hours * 3600}, secret, algorithm="HS256")


# ------------------------------------------------------------ dependencies --
def get_db(request: Request):
    db: Session = request.app.state.sessions()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        claims = jwt.decode(creds.credentials, request.app.state.settings.secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    user = db.get(User, claims.get("sub"))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User no longer exists")
    return user


async def current_device(request: Request, db: Session = Depends(get_db),
                         x_device_id: str = Header(...), x_timestamp: str = Header(...),
                         x_signature: str = Header(...)) -> Device:
    device = db.get(Device, x_device_id)
    body = await request.body()
    if device is None or not verify_request(device.secret, request.method, request.url.path,
                                            x_timestamp, body, x_signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad device signature")
    return device


# ------------------------------------------------------------ throttling ----
class LoginThrottle:
    """At most `limit` failed logins per email per `window` seconds (in memory)."""

    def __init__(self, limit: int = 8, window: int = 900):
        self.limit, self.window = limit, window
        self._fails: dict[str, deque] = defaultdict(deque)

    def blocked(self, key: str) -> bool:
        q = self._fails[key]
        while q and time.time() - q[0] > self.window:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, key: str) -> None:
        self._fails[key].append(time.time())

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)
