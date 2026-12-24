"""Database models (SQLAlchemy 2.0). SQLite for development, PostgreSQL in production."""
import time
import uuid

from sqlalchemy import (JSON, Boolean, Float, ForeignKey, Integer, String, Text, create_engine)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


def _uuid() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    password_hash: Mapped[str] = mapped_column(String(100))  # "" = no password (made with Google)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    email_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    devices: Mapped[list["Device"]] = relationship(back_populates="owner", cascade="all, delete-orphan")


class GoogleLogin(Base):
    """The Google account that signs in to a WinSight user ("Sign in with Google").

    A table of its own, so an existing database gains it at start-up (create_all) with no
    migration of the users table. One Google account per user and per Google `sub`.
    """
    __tablename__ = "google_logins"
    sub: Mapped[str] = mapped_column(String(255), primary_key=True)  # Google's stable account id
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    email: Mapped[str] = mapped_column(String(254), default="")  # the Google email when linked
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class EnrollCode(Base):
    __tablename__ = "enroll_codes"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    device_name: Mapped[str] = mapped_column(String(100))
    expires_at: Mapped[float] = mapped_column(Float)
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    hostname: Mapped[str] = mapped_column(String(100), default="")
    os: Mapped[str] = mapped_column(String(200), default="")
    agent_version: Mapped[str] = mapped_column(String(20), default="")
    secret: Mapped[str] = mapped_column(String(100))  # HMAC key for agent requests
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    last_seen: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(20), default="unknown")  # ok / warning / incident
    risk: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[dict] = mapped_column(JSON, default=dict)  # latest summary from the agent
    owner: Mapped[User] = relationship(back_populates="devices")


class Snapshot(Base):
    """Periodic summary pushed by the agent (not raw telemetry: that stays on the PC)."""
    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    ts: Mapped[float] = mapped_column(Float, index=True)
    cpu_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mem_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    commit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    disk_busy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(20), default="ok")


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    agent_incident_id: Mapped[str] = mapped_column(String(64), index=True)  # idempotency key
    kind: Mapped[str] = mapped_column(String(20))  # predicted / slowdown / exhaustion / failure / suspicious / network
    status: Mapped[str] = mapped_column(String(20), default="open")  # open / resolved / acknowledged
    started_at: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk: Mapped[float | None] = mapped_column(Float, nullable=True)
    cause: Mapped[str | None] = mapped_column(String(40), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    explanation: Mapped[list] = mapped_column(JSON, default=list)  # top SHAP factors
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)  # processes, events, timeline
    recommendations: Mapped[list] = mapped_column(JSON, default=list)
    alerted: Mapped[bool] = mapped_column(Boolean, default=False)


class Command(Base):
    __tablename__ = "commands"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    incident_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(20))
    target: Mapped[dict] = mapped_column(JSON)  # pid, name, create_time
    nonce: Mapped[str] = mapped_column(String(32), default=_uuid)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    expires_at: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    # queued -> delivered -> succeeded / failed / rejected ; or expired
    signature: Mapped[str] = mapped_column(String(200))
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class PushSubscription(Base):
    """Web Push endpoint of one browser/phone where the user enabled notifications."""
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class FcmToken(Base):
    """Firebase Cloud Messaging token of one installed WinSight Android app."""
    __tablename__ = "fcm_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(4096), unique=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class AlertLog(Base):
    __tablename__ = "alert_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(32), index=True)
    incident_id: Mapped[str] = mapped_column(String(32))
    channel: Mapped[str] = mapped_column(String(20))
    ok: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[str] = mapped_column(Text, default="")
    ts: Mapped[float] = mapped_column(Float, default=time.time)


def make_session_factory(url: str):
    kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    engine = create_engine(url, **kw)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)
