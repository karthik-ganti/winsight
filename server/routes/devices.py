"""Dashboard API: devices, incidents, remote commands (user-authenticated)."""
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from protocol import TAB_ACTIONS, sign_command

from ..models import Command, Device, EnrollCode, Incident, Snapshot, User
from ..schemas import CommandIn, EnrollCodeIn
from ..security import current_user, get_db

router = APIRouter(prefix="/api", tags=["dashboard"])
ONLINE_S = 90
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


def device_out(d: Device) -> dict:
    online = d.last_seen is not None and time.time() - d.last_seen < ONLINE_S
    return {"id": d.id, "name": d.name, "hostname": d.hostname, "os": d.os,
            "agent_version": d.agent_version, "last_seen": d.last_seen, "online": online,
            "state": d.state if online else "offline", "risk": d.risk, "status": d.status}


def incident_out(i: Incident) -> dict:
    return {c: getattr(i, c) for c in (
        "id", "device_id", "kind", "status", "started_at", "updated_at", "ended_at", "risk",
        "cause", "confidence", "uncertain", "summary", "explanation", "evidence", "recommendations")}


def command_out(c: Command) -> dict:
    return {"id": c.id, "action": c.action, "target": c.target, "status": c.status,
            "created_at": c.created_at, "expires_at": c.expires_at, "result": c.result,
            "incident_id": c.incident_id}


def own_device(db: Session, user: User, device_id: str) -> Device:
    d = db.get(Device, device_id)
    if d is None or d.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    return d


# ---------------------------------------------------------------- devices --
@router.post("/devices/enroll-code", status_code=201)
def create_enroll_code(body: EnrollCodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    db.add(EnrollCode(code=code, user_id=user.id, device_name=body.device_name,
                      expires_at=time.time() + 900))
    db.commit()
    return {"code": code, "expires_in": 900}


@router.get("/devices")
def list_devices(user: User = Depends(current_user), db: Session = Depends(get_db)):
    devs = db.scalars(select(Device).where(Device.user_id == user.id).order_by(Device.created_at)).all()
    return [device_out(d) for d in devs]


@router.get("/devices/{device_id}")
def get_device(device_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return device_out(own_device(db, user, device_id))


@router.delete("/devices/{device_id}", status_code=204)
def delete_device(device_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(own_device(db, user, device_id))
    db.commit()


@router.get("/devices/{device_id}/snapshots")
def snapshots(device_id: str, minutes: int = 60, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    own_device(db, user, device_id)
    since = time.time() - min(max(minutes, 1), 7 * 24 * 60) * 60
    rows = db.scalars(select(Snapshot).where(Snapshot.device_id == device_id, Snapshot.ts >= since)
                      .order_by(Snapshot.ts)).all()
    return [{"ts": r.ts, "cpu_pct": r.cpu_pct, "mem_pct": r.mem_pct, "commit_pct": r.commit_pct,
             "disk_busy_pct": r.disk_busy_pct, "risk": r.risk, "state": r.state} for r in rows]


# -------------------------------------------------------------- incidents --
@router.get("/incidents")
def list_incidents(device_id: str | None = None, status_: str | None = Query(None, alias="status"),
                   limit: int = 50,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    ids = [d.id for d in db.scalars(select(Device).where(Device.user_id == user.id)).all()]
    q = select(Incident).where(Incident.device_id.in_(ids))
    if device_id:
        q = q.where(Incident.device_id == device_id)
    if status_:
        q = q.where(Incident.status == status_)
    rows = db.scalars(q.order_by(Incident.started_at.desc()).limit(min(limit, 200))).all()
    return [incident_out(i) for i in rows]


@router.get("/incidents/{incident_id}")
def get_incident(incident_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    own_device(db, user, inc.device_id)
    cmds = db.scalars(select(Command).where(Command.incident_id == incident_id)).all()
    return {**incident_out(inc), "commands": [command_out(c) for c in cmds]}


@router.post("/incidents/{incident_id}/ack")
def ack_incident(incident_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    own_device(db, user, inc.device_id)
    if inc.status == "open":
        inc.status = "acknowledged"
        db.commit()
    return incident_out(inc)


# --------------------------------------------------------------- commands --
@router.post("/devices/{device_id}/commands", status_code=201)
def create_command(device_id: str, body: CommandIn, request: Request,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not body.confirm:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Remote actions must be explicitly confirmed")
    device = own_device(db, user, device_id)
    recent = db.scalars(select(Command).where(Command.device_id == device_id,
                                              Command.created_at > time.time() - 60)).all()
    if len(recent) >= 5:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many actions in the last minute")
    s = request.app.state.settings
    cmd = Command(device_id=device.id, user_id=user.id, incident_id=body.incident_id,
                  action=body.action,
                  target={"pid": body.pid, "name": body.process_name, "create_time": body.create_time,
                          "tree": body.tree,
                          **({"tab_id": body.tab_id, "site": body.site} if body.action in TAB_ACTIONS else {})},
                  expires_at=time.time() + s.command_ttl_s, signature="")
    db.add(cmd)
    db.flush()
    cmd.signature = sign_command(request.app.state.signing_key, command_payload(cmd))
    db.commit()
    return command_out(cmd)


@router.get("/devices/{device_id}/commands")
def list_commands(device_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    own_device(db, user, device_id)
    rows = db.scalars(select(Command).where(Command.device_id == device_id)
                      .order_by(Command.created_at.desc()).limit(50)).all()
    return [command_out(c) for c in rows]


def command_payload(c: Command) -> dict:
    """Exactly what is signed and what the agent verifies."""
    return {"id": c.id, "device_id": c.device_id, "action": c.action, "target": c.target,
            "nonce": c.nonce, "expires_at": c.expires_at}
