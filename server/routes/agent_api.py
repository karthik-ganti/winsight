"""Agent-facing API. Every call except enrollment is HMAC-signed by the device."""
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from protocol import public_key_pem

from ..models import Command, Device, EnrollCode, Incident, Snapshot
from ..notify import maybe_alert
from ..schemas import AgentEnrollIn, CommandResultIn, HeartbeatIn, IncidentIn
from ..security import current_device, get_db
from .devices import command_payload

router = APIRouter(prefix="/api/agent", tags=["agent"])
ALERT_KINDS = {"predicted", "slowdown", "exhaustion", "suspicious", "failure", "network"}


@router.post("/enroll", status_code=201)
def enroll(body: AgentEnrollIn, request: Request, db: Session = Depends(get_db)):
    code = db.get(EnrollCode, body.code.strip().upper())
    if code is None or code.used or code.expires_at < time.time():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired enrollment code")
    code.used = True
    device = Device(user_id=code.user_id, name=code.device_name, hostname=body.hostname,
                    os=body.os, agent_version=body.agent_version, secret=secrets.token_urlsafe(32))
    db.add(device)
    db.commit()
    return {"device_id": device.id, "device_secret": device.secret,
            "command_public_key": public_key_pem(request.app.state.signing_key)}


@router.post("/heartbeat")
def heartbeat(body: HeartbeatIn, request: Request, device: Device = Depends(current_device),
              db: Session = Depends(get_db)):
    now = time.time()
    device = db.merge(device)
    device.last_seen = now
    device.state, device.risk = body.state, body.risk
    device.agent_version = body.agent_version or device.agent_version
    device.status = {"cpu_pct": body.cpu_pct, "mem_pct": body.mem_pct, "commit_pct": body.commit_pct,
                     "disk_busy_pct": body.disk_busy_pct,
                     "top_processes": [p.model_dump(exclude_none=True) for p in body.top_processes],
                     "programs": [p.model_dump(exclude_none=True) for p in body.programs],
                     "suspended": [p.model_dump(exclude_none=True) for p in body.suspended],
                     "net_sent_bps": body.net_sent_bps, "net_recv_bps": body.net_recv_bps,
                     "top_network": [t.model_dump() for t in body.top_network]}
    db.add(Snapshot(device_id=device.id, ts=body.ts, cpu_pct=body.cpu_pct, mem_pct=body.mem_pct,
                    commit_pct=body.commit_pct, disk_busy_pct=body.disk_busy_pct,
                    risk=body.risk, state=body.state))
    if secrets.randbelow(200) == 0:  # occasional retention cleanup
        cutoff = now - request.app.state.settings.snapshot_retention_days * 86400
        db.execute(delete(Snapshot).where(Snapshot.ts < cutoff))
    # Deliver pending commands (signed), expire stale ones.
    out = []
    for c in db.scalars(select(Command).where(Command.device_id == device.id,
                                              Command.status == "queued")).all():
        if c.expires_at < now:
            c.status, c.updated_at = "expired", now
            continue
        c.status, c.updated_at = "delivered", now
        out.append({"payload": command_payload(c), "signature": c.signature})
    db.commit()
    return {"commands": out, "server_time": now}


@router.post("/incidents")
def upsert_incident(body: IncidentIn, request: Request, device: Device = Depends(current_device),
                    db: Session = Depends(get_db)):
    inc = db.scalars(select(Incident).where(Incident.device_id == device.id,
                                            Incident.agent_incident_id == body.agent_incident_id)).first()
    fields = body.model_dump()
    if inc is None:
        inc = Incident(device_id=device.id, **fields)
        db.add(inc)
    else:
        for k, v in fields.items():
            if k == "status" and inc.status == "acknowledged" and v == "open":
                continue  # keep the user's acknowledgement
            setattr(inc, k, v)
    inc.updated_at = time.time()
    db.commit()
    channels = []
    if body.status == "open" and body.kind in ALERT_KINDS:
        device = db.get(Device, device.id)
        senders = {"fcm": request.app.state.fcm_sender,
                   **(getattr(request.app.state, "alert_senders", None) or {})}
        channels = maybe_alert(db, request.app.state.settings, device, inc, senders)
    return {"id": inc.id, "alerted": channels}


@router.post("/commands/{command_id}/result")
def command_result(command_id: str, body: CommandResultIn, device: Device = Depends(current_device),
                   db: Session = Depends(get_db)):
    c = db.get(Command, command_id)
    if c is None or c.device_id != device.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Command not found")
    c.status, c.updated_at = body.status, time.time()
    c.result = {"detail": body.detail, "recovered": body.recovered, "after": body.after}
    db.commit()
    return {"ok": True}
