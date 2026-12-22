"""Alert delivery: Telegram and e-mail, with a per-device cooldown.

Telegram setup: create a bot with @BotFather, set TELEGRAM_BOT_TOKEN, then the
user messages the bot and stores their chat id in Settings on the dashboard.
"""
import logging
import smtplib
import time
from email.message import EmailMessage

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import AlertLog, Device, FcmToken, Incident, PushSubscription, User
from .push import send_push

log = logging.getLogger("winsight.notify")

CAUSE_TEXT = {
    "cpu_runaway": "a runaway process is saturating the CPU",
    "memory_leak": "memory is being exhausted (likely a leak)",
    "disk_bottleneck": "the disk is saturated",
    "resource_leak": "a process is leaking handles/threads",
    "app_crash": "an application keeps crashing",
    "normal_heavy": "a legitimate heavy workload",
    "suspicious": "suspicious background activity",
    "normal": "no known fault pattern",
}


HEADS = {"predicted": "Slowdown predicted", "slowdown": "Slowdown detected",
         "exhaustion": "Memory exhaustion", "failure": "Failure detected",
         "suspicious": "Suspicious activity", "network": "Unusual network activity"}
# Short cause names for phone notifications (same wording as the dashboard)
CAUSE_LABEL = {
    "cpu_runaway": "Runaway CPU process", "memory_leak": "Memory leak / exhaustion",
    "disk_bottleneck": "Disk bottleneck", "resource_leak": "Handle / thread leak",
    "app_crash": "Application crashes", "normal_heavy": "Legitimate heavy workload",
    "suspicious": "Suspicious activity", "suspicious_upload": "Suspicious upload",
    "network_scan": "Network scan", "network_flood": "Packet flood",
}


def app_headline(device: Device, inc: Incident) -> tuple[str, str]:
    """Title and body for the Android app: no process names or evidence (see server/fcm.py)."""
    title = f"{HEADS.get(inc.kind, 'Incident')} on {device.name}"
    cause = CAUSE_LABEL.get(inc.cause or "")
    if cause is None:
        body = "Tap to see where the load came from"
    else:
        if inc.uncertain:  # the model cannot rule out another cause (see the incident page)
            body = f"Most likely: {cause}" + (f" ({inc.confidence:.0%})" if inc.confidence is not None else "") \
                + ", not certain"
        else:
            body = f"Likely cause: {cause}"
            if inc.confidence is not None:
                body += f" · {inc.confidence:.0%} confident"
    return title, body


def format_alert(device: Device, inc: Incident, settings: Settings) -> tuple[str, str]:
    cause = CAUSE_TEXT.get(inc.cause or "", inc.cause or "unknown cause")
    source = ((inc.evidence or {}).get("attribution") or {}).get("text")
    if inc.cause == "normal" and source:  # no known fault pattern: where the load came from
        cause = f"{source[0].lower()}{source[1:]} (not a known fault pattern)"
    elif inc.uncertain:
        cause = f"uncertain - possibly {cause}"
    head = HEADS.get(inc.kind, "Incident")
    lines = [f"WinSight: {head} on {device.name}", f"Likely cause: {cause}"]
    if inc.confidence is not None:
        lines.append(f"Confidence: {inc.confidence:.0%}")
    if inc.risk is not None:
        lines.append(f"Risk: {inc.risk:.0%}")
    top = (inc.evidence or {}).get("top_process")
    if top:
        lines.append(f"Top process: {top.get('name')} (PID {top.get('pid')})")
    for r in (inc.recommendations or [])[:2]:
        lines.append(f"- {r}")
    lines.append(f"Open: {settings.public_url}/#/incident/{inc.id}")
    return f"WinSight: {head} on {device.name}", "\n".join(lines)


def send_telegram(token: str, chat_id: str, text: str) -> tuple[bool, str]:
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat_id, "text": text}, timeout=10)
        return r.ok, r.text[:200]
    except requests.RequestException as exc:
        return False, str(exc)[:200]


def send_email(s: Settings, to: str, subject: str, body: str) -> tuple[bool, str]:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from or s.smtp_user, to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return True, "sent"
    except (OSError, smtplib.SMTPException) as exc:
        return False, str(exc)[:200]


def maybe_alert(db: Session, settings: Settings, device: Device, inc: Incident,
                senders: dict | None = None) -> list[str]:
    """Send alerts for an incident unless already alerted or in cooldown. Returns channels used."""
    if inc.alerted:
        return []
    last = db.scalars(select(AlertLog).where(AlertLog.device_id == device.id, AlertLog.ok)
                      .order_by(AlertLog.ts.desc()).limit(1)).first()
    if last and time.time() - last.ts < settings.alert_cooldown_s:
        return []
    senders = {"telegram": send_telegram, "email": send_email, "push": send_push, **(senders or {})}
    user: User = device.owner
    subject, text = format_alert(device, inc, settings)
    used = []
    if settings.telegram_bot_token and user.telegram_chat_id:
        ok, detail = senders["telegram"](settings.telegram_bot_token, user.telegram_chat_id, text)
        db.add(AlertLog(device_id=device.id, incident_id=inc.id, channel="telegram", ok=ok, detail=detail))
        if ok:
            used.append("telegram")
    if settings.smtp_host and user.email_alerts:
        ok, detail = senders["email"](settings, user.email, subject, text)
        db.add(AlertLog(device_id=device.id, incident_id=inc.id, channel="email", ok=ok, detail=detail))
        if ok:
            used.append("email")
    subs = db.scalars(select(PushSubscription).where(PushSubscription.user_id == user.id)).all()
    if subs:
        payload = {"title": subject.removeprefix("WinSight: "), "body": "\n".join(text.split("\n")[1:3]),
                   "url": f"/#/incident/{inc.id}", "tag": f"incident-{inc.id}"}
        delivered = 0
        for sub in subs:
            info = {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}
            ok, detail, gone = senders["push"](settings.vapid_key_path, settings.vapid_subject, info, payload)
            delivered += ok
            if gone:  # browser unsubscribed or app uninstalled
                db.delete(sub)
            elif not ok:
                log.warning("push to %s failed: %s", sub.endpoint[:60], detail)
        db.add(AlertLog(device_id=device.id, incident_id=inc.id, channel="push", ok=delivered > 0,
                        detail=f"{delivered}/{len(subs)} delivered"))
        if delivered:
            used.append("push")
    fcm = senders.get("fcm")
    tokens = db.scalars(select(FcmToken).where(FcmToken.user_id == user.id)).all() if fcm else []
    if tokens:
        # Headline only: FCM is not end-to-end encrypted (see server/fcm.py).
        title, body = app_headline(device, inc)
        data = {"incident_id": inc.id, "device_id": device.id, "kind": inc.kind}
        delivered = 0
        for t in tokens:
            ok, detail, gone = fcm(t.token, title, body, data)
            delivered += ok
            if gone:
                db.delete(t)
            elif not ok:
                log.warning("app push failed: %s", detail)
        db.add(AlertLog(device_id=device.id, incident_id=inc.id, channel="app", ok=delivered > 0,
                        detail=f"{delivered}/{len(tokens)} delivered"))
        if delivered:
            used.append("app")
    inc.alerted = bool(used)
    db.commit()
    return used
