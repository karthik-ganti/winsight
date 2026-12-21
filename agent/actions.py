"""Remote-action executor: the agent-side safety layer.

A command from the cloud is executed only if ALL of these hold:
  1. Ed25519 signature verifies against the server key pinned at enrollment
  2. it is addressed to this device and has not expired
  3. its nonce has never been seen before (no replays)
  4. the action is on the allowlist (suspend / resume / lower_priority / terminate, and
     close_tab / discard_tab for one browser tab, done by the WinSight browser extension)
  5. the target PID still belongs to the same program (name + start time match)
  6. the target is not protected: OS-critical processes, security software,
     the desktop shell, the agent itself, or processes of other users / SYSTEM
After acting, the agent waits and reports whether the system recovered.
"""
import json
import logging
import os
import time
from pathlib import Path

import psutil

from agent.browser import browser_family, browser_role, role_label
from protocol import ALLOWED_ACTIONS, TAB_ACTIONS, load_public_key, verify_command

log = logging.getLogger("agent.actions")

PROTECTED = {
    "system", "idle", "registry", "memory compression", "secure system", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "conhost.exe", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "smartscreen.exe", "audiodg.exe", "spoolsv.exe", "wudfhost.exe",
    "winsightagent.exe", "winsight.exe", "winsightdashboard.exe",
}


class ActionFailed(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class ProcessActions:
    """Suspend / resume / lower priority / end a process, with the safety checks of items 5-6
    above. Used directly by the dashboard on the PC itself (the user is at the keyboard) and,
    behind signature checks, by ActionExecutor for commands from the cloud.

    Processes paused this way are listed in <state_dir>/suspended.json, shared by the agent and
    the local dashboard, so either can show and resume them.
    """

    def __init__(self, state_dir: Path):
        self.suspended_file = Path(state_dir) / "suspended.json"
        self.protected_pids = {os.getpid(), *[p.pid for p in psutil.Process().parents()]}
        try:
            self.user = psutil.Process().username()
        except psutil.Error:
            self.user = None


    def check_target(self, target: dict) -> tuple[bool, str]:
        pid = target.get("pid")
        try:
            p = psutil.Process(int(pid))
            name, ctime = p.name(), p.create_time()
            user = p.username()
        except (psutil.Error, TypeError, ValueError):
            return False, "process not found"
        if name.lower() in PROTECTED or p.pid in self.protected_pids or p.pid <= 4:
            return False, f"{name} is protected"
        want = (target.get("name") or "").lower()
        if want and want.removesuffix(".exe") != name.lower().removesuffix(".exe"):
            return False, "PID now belongs to a different program"
        if target.get("create_time") and abs(float(target["create_time"]) - ctime) > 2:
            return False, "PID was reused by a newer process"
        if self.user and user != self.user:
            return False, "process belongs to another user"
        return True, "ok"

    def execute(self, action: str, target: dict) -> str:
        if action in TAB_ACTIONS:  # the tab must still live in this process and show the same site
            from agent.browser_link import LINK
            status, detail = LINK.tab_command(action, target["pid"], target.get("tab_id"), target.get("site"))
            if status != "succeeded":
                raise ActionFailed(status, detail)
            return detail
        root = psutil.Process(int(target["pid"]))
        root_name = root.name()  # read before acting: a terminated process has no name
        kids = []
        if target.get("tree"):
            for c in root.children(recursive=True):
                try:
                    if c.name().lower() not in PROTECTED and c.pid not in self.protected_pids:
                        kids.append(c)
                except psutil.NoSuchProcess:
                    pass
        self._apply(action, root)  # errors on the target itself are reported as failures
        done = [root]
        for c in kids:
            try:
                self._apply(action, c)
                done.append(c)
            except psutil.NoSuchProcess:
                pass  # child exited on its own in the meantime
        self._track(action, done)
        if action == "terminate":
            gone, alive = psutil.wait_procs(done, timeout=5)
            for p in alive:
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
        return f"{action} applied to {root_name} (PID {root.pid})" + \
            (f" and {len(done) - 1} child process(es)" if len(done) > 1 else "")

    @property
    def suspended(self) -> dict[str, dict]:
        """Read fresh each time: the agent and the local dashboard both update the file."""
        try:
            return json.loads(self.suspended_file.read_text())
        except (OSError, ValueError):
            return {}

    def _track(self, action: str, procs: list) -> None:
        suspended = self.suspended
        for p in procs:
            key = str(p.pid)
            if action == "suspend":
                try:
                    rec = {"pid": p.pid, "name": p.name(), "create_time": p.create_time(), "since": time.time()}
                    if browser_family(rec["name"]):  # e.g. "Chrome tab" in the paused list
                        role = browser_role(rec["name"], " ".join(p.cmdline()))
                        if role_label(rec["name"], role):
                            rec.update(role=role, role_label=role_label(rec["name"], role))
                    suspended[key] = rec
                except psutil.Error:
                    pass
            elif action in ("resume", "terminate"):
                suspended.pop(key, None)
        self._save_suspended(suspended)

    def suspended_list(self) -> list[dict]:
        """Processes WinSight suspended that still exist and are still the same program."""
        suspended, alive = self.suspended, {}
        for key, rec in suspended.items():
            try:
                p = psutil.Process(rec["pid"])
                if abs(p.create_time() - rec["create_time"]) <= 2:
                    alive[key] = rec
            except (psutil.Error, KeyError, TypeError):
                pass
        if len(alive) != len(suspended):
            self._save_suspended(alive)
        return [{k: r[k] for k in ("pid", "name", "create_time", "role", "role_label") if k in r}
                for r in alive.values()]

    def _save_suspended(self, suspended: dict) -> None:
        try:
            self.suspended_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.suspended_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(suspended))
            tmp.replace(self.suspended_file)
        except OSError as exc:
            log.warning("could not save suspended list: %s", exc)

    @staticmethod
    def _apply(action: str, p: psutil.Process) -> None:
        if action == "suspend":
            p.suspend()
        elif action == "resume":
            p.resume()
        elif action == "lower_priority":
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        elif action == "terminate":
            p.terminate()


class ActionExecutor(ProcessActions):
    def __init__(self, device_id: str, public_key_pem: str, state_file: Path,
                 recovery_probe=None, settle_s: float = 15.0):
        super().__init__(Path(state_file).parent)
        self.device_id = device_id
        self.public_key = load_public_key(public_key_pem)
        self.state_file = Path(state_file)
        self.seen = set(json.loads(self.state_file.read_text())) if self.state_file.exists() else set()
        self.recovery_probe = recovery_probe  # callable -> dict with "risk"/"cpu_pct"/"state"
        self.settle_s = settle_s

    def handle(self, cmd: dict) -> dict:
        payload, sig = cmd.get("payload") or {}, cmd.get("signature", "")
        ok, why = self.check(payload, sig)
        if not ok:
            log.warning("rejected command %s: %s", payload.get("id"), why)
            return {"status": "rejected", "detail": why}
        self._remember(payload["nonce"])
        before = self.recovery_probe() if self.recovery_probe else {}
        try:
            detail = self.execute(payload["action"], payload["target"])
        except psutil.Error as exc:
            return {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        except ActionFailed as exc:
            return {"status": exc.status, "detail": exc.detail}
        result = {"status": "succeeded", "detail": detail}
        if self.recovery_probe and payload["action"] != "resume":
            time.sleep(self.settle_s)
            after = self.recovery_probe()
            result["after"] = {"before": before, "after": after}
            result["recovered"] = bool(after) and after.get("state") == "ok"
        return result

    def check(self, payload: dict, signature: str) -> tuple[bool, str]:
        if not verify_command(self.public_key, payload, signature):
            return False, "bad signature"
        if payload.get("device_id") != self.device_id:
            return False, "addressed to another device"
        if payload.get("expires_at", 0) < time.time():
            return False, "expired"
        if payload.get("nonce") in self.seen:
            return False, "replayed"
        if payload.get("action") not in ALLOWED_ACTIONS:
            return False, "action not allowed"
        return self.check_target(payload.get("target") or {})

    def _remember(self, nonce: str) -> None:
        self.seen.add(nonce)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(sorted(self.seen)[-5000:]))
