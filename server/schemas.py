"""Request / response schemas."""
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from protocol import ALLOWED_ACTIONS, TAB_ACTIONS


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=100)
    remember: bool = False  # longer session (the Android app)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or v.startswith("@") or v.endswith("@") or " " in v:
            raise ValueError("invalid email")
        return v


class LoginIn(BaseModel):
    email: str
    password: str
    remember: bool = False  # longer session (the Android app)


class GoogleLoginIn(BaseModel):
    id_token: str = Field(min_length=20, max_length=8192)  # from Google, checked by the server
    # Given once, to connect Google to an existing account that has a password
    password: str | None = Field(default=None, max_length=128)
    remember: bool = False


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AlertSettingsIn(BaseModel):
    telegram_chat_id: str | None = Field(default=None, max_length=64)
    email_alerts: bool = True


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=1000, pattern=r"^https://")
    keys: PushKeys


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=1000)


class FcmTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=4096, pattern=r"^[A-Za-z0-9_:\-]+$")


class EnrollCodeIn(BaseModel):
    device_name: str = Field(min_length=1, max_length=100)


class AgentEnrollIn(BaseModel):
    code: str
    hostname: str = Field(default="", max_length=100)
    os: str = Field(default="", max_length=200)
    agent_version: str = Field(default="", max_length=20)


class TabInfo(BaseModel):
    """A browser tab hosted by a process, named by the WinSight browser extension (site only)."""
    browser: str | None = Field(default=None, max_length=20)
    tab_id: int | None = None
    site: str = Field(default="", max_length=255)
    title: str | None = Field(default=None, max_length=120)
    visible: bool = False
    focused: bool = False
    audible: bool = False
    frame: Literal["main", "embedded"] = "main"
    in_tab: str | None = Field(default=None, max_length=255)


class ProcessInfo(BaseModel):
    pid: int
    name: str = Field(max_length=200)
    create_time: float | None = None
    cpu_pct: float | None = None
    private_mb: float | None = None
    handles: int | None = None
    role: str | None = Field(default=None, max_length=40)          # browser: tab / extension / gpu ...
    role_label: str | None = Field(default=None, max_length=80)    # e.g. "Chrome tab"
    tabs: list[TabInfo] = Field(default_factory=list, max_length=6)
    tab_label: str | None = Field(default=None, max_length=300)    # e.g. "www.example.com (hidden tab)"
    # plain-language fields (agent 0.8.1+, agent/programs.py)
    display_name: str | None = Field(default=None, max_length=120)  # e.g. "Google Chrome"
    about: str | None = Field(default=None, max_length=120)         # e.g. "Web browser" (agent 0.8.4+)
    tree: bool | None = None                                         # paused with its worker processes
    category: Literal["windows", "browser", "app"] | None = None
    publisher: str | None = Field(default=None, max_length=120)
    can_act: bool | None = None                                      # False: Windows / admin service
    note: str | None = Field(default=None, max_length=400)           # why WinSight cannot change it


class ProgramInfo(ProcessInfo):
    """All processes of one program together; pid etc. are its busiest process (target of actions)."""
    count: int = 1
    total_cpu_pct: float | None = None
    total_private_mb: float | None = None


class NetTalker(BaseModel):
    """A program talking to the network: counts only, never addresses."""
    pid: int
    name: str = Field(max_length=200)
    net_bps: float | None = None
    remote_ips_60s: int = 0
    connections: int = 0
    half_open: int = 0


class HeartbeatIn(BaseModel):
    ts: float
    cpu_pct: float | None = None
    mem_pct: float | None = None
    commit_pct: float | None = None
    disk_busy_pct: float | None = None
    risk: float | None = Field(default=None, ge=0, le=1)
    state: Literal["ok", "warning", "incident"] = "ok"
    top_processes: list[ProcessInfo] = Field(default_factory=list, max_length=20)
    programs: list[ProgramInfo] = Field(default_factory=list, max_length=12)
    suspended: list[ProgramInfo] = Field(default_factory=list, max_length=50)
    net_sent_bps: float | None = None
    net_recv_bps: float | None = None
    top_network: list[NetTalker] = Field(default_factory=list, max_length=8)
    agent_version: str = ""


class IncidentIn(BaseModel):
    agent_incident_id: str = Field(max_length=64)
    kind: Literal["predicted", "slowdown", "exhaustion", "failure", "suspicious", "network"]
    status: Literal["open", "resolved"] = "open"
    started_at: float
    ended_at: float | None = None
    risk: float | None = None
    cause: str | None = Field(default=None, max_length=40)
    confidence: float | None = None
    uncertain: bool = False
    summary: str = Field(default="", max_length=2000)
    explanation: list = Field(default_factory=list, max_length=30)
    evidence: dict = Field(default_factory=dict)
    recommendations: list = Field(default_factory=list, max_length=20)


class CommandIn(BaseModel):
    action: Literal[ALLOWED_ACTIONS]  # type: ignore[valid-type]
    pid: int = Field(gt=4)  # never the System / Idle processes
    process_name: str = Field(max_length=200)
    create_time: float | None = None  # guards against PID reuse
    tree: bool = False  # also apply to the process's children (e.g. a runaway worker pool)
    incident_id: str | None = None
    confirm: bool = False
    tab_id: int | None = None  # close_tab / discard_tab: which tab of the process
    site: str | None = Field(default=None, max_length=255)  # the agent refuses if the tab shows another site

    @model_validator(mode="after")
    def _tab(self):
        if self.action in TAB_ACTIONS and self.tab_id is None:
            raise ValueError("tab actions need a tab_id")
        return self


class CommandResultIn(BaseModel):
    status: Literal["succeeded", "failed", "rejected"]
    detail: str = Field(default="", max_length=1000)
    recovered: bool | None = None  # did the system recover after the action?
    after: dict = Field(default_factory=dict)
