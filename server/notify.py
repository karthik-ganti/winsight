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
from .models import AlertLog, Device, Incident, User

log = logging.getLogger("winsight.notify")

CAUSE_TEXT = {
    "cpu_runaway": "a runaway process is saturating the CPU",
    "memory_leak": "memory is being exhausted (likely a leak)",
    "disk_bottleneck": "the disk is saturated",
    "resource_leak": "a process is leaking handles/threads",
    "app_crash": "an application keeps crashing",
    "normal_heavy": "a legitimate heavy workload",
    "suspicious": "suspicious background activity",
    "normal": "no specific cause",
}


def format_alert(device: Device, inc: Incident, settings: Settings) -> tuple[str, str]:
    cause = CAUSE_TEXT.get(inc.cause or "", inc.cause or "unknown cause")
    if inc.uncertain:
        cause = f"uncertain - possibly {cause}"
    head = {"predicted": "Slowdown predicted", "slowdown": "Slowdown detected",
            "exhaustion": "Memory exhaustion", "failure": "Failure detected",
            "suspicious": "Suspicious activity"}.get(inc.kind, "Incident")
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
    senders = senders or {"telegram": send_telegram, "email": send_email}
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
    inc.alerted = bool(used)
    db.commit()
    return used
