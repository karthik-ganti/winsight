"""User accounts, login and alert settings."""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import User
from ..schemas import AlertSettingsIn, LoginIn, RegisterIn, TokenOut
from ..security import check_password, current_user, get_db, hash_password, make_token

router = APIRouter(prefix="/api", tags=["users"])


@router.post("/auth/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    if not request.app.state.settings.open_registration and db.scalars(select(User.id)).first() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed on this server")
    if db.scalars(select(User).where(User.email == body.email)).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    user = User(email=body.email, name=body.name, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    return TokenOut(access_token=_token(request, user, body.remember))


def _token(request: Request, user: User, remember: bool) -> str:
    s = request.app.state.settings
    return make_token(user.id, s.secret_key, s.remember_days * 24 if remember else s.token_hours)


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    key = body.email.strip().lower()
    throttle = request.app.state.login_throttle
    if throttle.blocked(key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts, try later")
    user = db.scalars(select(User).where(User.email == key)).first()
    if user is None or not check_password(body.password, user.password_hash):
        throttle.fail(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    throttle.reset(key)
    return TokenOut(access_token=_token(request, user, body.remember))


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "email": user.email, "name": user.name,
            "telegram_chat_id": user.telegram_chat_id, "email_alerts": user.email_alerts}


@router.put("/me/alerts")
def update_alerts(body: AlertSettingsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    u.telegram_chat_id = (body.telegram_chat_id or "").strip() or None
    u.email_alerts = body.email_alerts
    db.commit()
    return {"ok": True}


@router.get("/config")
def public_config(request: Request):
    s = request.app.state.settings
    return {"telegram": bool(s.telegram_bot_token), "email": bool(s.smtp_host), "push": True,
            "app_push": request.app.state.fcm_sender is not None,
            "agent_download": s.agent_download, "app_download": s.app_download}
