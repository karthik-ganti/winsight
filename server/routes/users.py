"""User accounts, login (password or Google) and alert settings."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..google_auth import GoogleTokenError
from ..models import GoogleLogin, User
from ..schemas import AlertSettingsIn, GoogleLoginIn, LoginIn, RegisterIn, TokenOut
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


@router.post("/auth/google", response_model=TokenOut)
def google_login(body: GoogleLoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Sign in with a Google ID token ("Sign in with Google" in the Android app and the website).

    1. The Google account was connected before: signed in.
    2. An account already uses the same email: connected, but only once its password is given.
       Sign-up does not verify email addresses, so trusting the email alone would hand the
       Google account's sign-ins to whoever registered that address first.
    3. Otherwise a new account without a password, if this server accepts new accounts.
    """
    try:
        claims = request.app.state.google_verifier.verify(body.id_token)
    except GoogleTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))
    sub, email = claims["sub"], claims["email"]

    link = db.get(GoogleLogin, sub)
    if link is not None:
        user = db.get(User, link.user_id)
        if user is not None:
            return TokenOut(access_token=_token(request, user, body.remember))
        db.delete(link)  # its user was deleted
        db.flush()

    user = db.scalars(select(User).where(User.email == email)).first()
    if user is not None:
        if db.scalars(select(GoogleLogin).where(GoogleLogin.user_id == user.id)).first():
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "This WinSight account is connected to a different Google account")
        if not body.password:
            raise HTTPException(status.HTTP_409_CONFLICT, {
                "code": "password_required", "email": email,
                "message": f"Enter the WinSight password of {email} once to connect Google"})
        throttle = request.app.state.login_throttle
        if throttle.blocked(email):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts, try later")
        if not check_password(body.password, user.password_hash):
            throttle.fail(email)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password")
        throttle.reset(email)
        db.add(GoogleLogin(sub=sub, user_id=user.id, email=email))
        db.commit()
        return TokenOut(access_token=_token(request, user, body.remember))

    if not request.app.state.settings.open_registration and db.scalars(select(User.id)).first() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"No WinSight account uses {email}, and this server does not accept new accounts")
    user = User(email=email, name=str(claims.get("name") or "")[:100], password_hash="")
    db.add(user)
    db.flush()
    db.add(GoogleLogin(sub=sub, user_id=user.id, email=email))
    db.commit()
    response.status_code = status.HTTP_201_CREATED
    return TokenOut(access_token=_token(request, user, body.remember))


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    google = db.scalars(select(GoogleLogin).where(GoogleLogin.user_id == user.id)).first()
    return {"id": user.id, "email": user.email, "name": user.name,
            "telegram_chat_id": user.telegram_chat_id, "email_alerts": user.email_alerts,
            "google": google.email if google else None, "has_password": bool(user.password_hash)}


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
            "agent_download": s.agent_download, "app_download": s.app_download,
            # the website's "Sign in with Google" button (the first id is the Web client id)
            "google_client_id": s.google_client_ids[0] if s.google_client_ids else None}
