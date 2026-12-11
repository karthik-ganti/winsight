"""Web Push subscriptions of the signed-in user's browsers / phones."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import PushSubscription, User
from ..schemas import PushSubscriptionIn, PushUnsubscribeIn
from ..security import current_user, get_db

router = APIRouter(prefix="/api/push", tags=["push"])


@router.get("/key")
def vapid_public_key(request: Request):
    return {"public_key": request.app.state.vapid_public_key}


@router.post("/subscribe", status_code=201)
def subscribe(body: PushSubscriptionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sub = db.scalars(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint)).first()
    if sub is None:
        sub = PushSubscription(endpoint=body.endpoint)
        db.add(sub)
    sub.user_id, sub.p256dh, sub.auth = user.id, body.keys.p256dh, body.keys.auth
    db.commit()
    return {"ok": True}


@router.post("/unsubscribe")
def unsubscribe(body: PushUnsubscribeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint,
                                              PushSubscription.user_id == user.id))
    db.commit()
    return {"ok": True}
