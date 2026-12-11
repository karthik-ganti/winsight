"""Remote-action executor: the agent-side safety layer.

A command from the cloud is executed only if ALL of these hold:
  1. Ed25519 signature verifies against the server key pinned at enrollment
  2. it is addressed to this device and has not expired
  3. its nonce has never been seen before (no replays)
  4. the action is on the allowlist (suspend / resume / lower_priority / terminate)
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

from protocol import ALLOWED_ACTIONS, load_public_key, verify_command

log = logging.getLogger("agent.actions")

PROTECTED = {
    "system", "idle", "registry", "memory compression", "secure system", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "conhost.exe", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "smartscreen.exe", "audiodg.exe", "spoolsv.exe", "wudfhost.exe",
}


class ActionExecutor:
    def __init__(self, device_id: str, public_key_pem: str, state_file: Path,
                 recovery_probe=None, settle_s: float = 15.0):
        self.device_id = device_id
        self.public_key = load_public_key(public_key_pem)
        self.state_file = Path(state_file)
        self.seen = set(json.loads(self.state_file.read_text())) if self.state_file.exists() else set()
        self.recovery_probe = recovery_probe  # callable -> dict with "risk"/"cpu_pct"/"state"
        self.settle_s = settle_s
        self.protected_pids = {os.getpid(), *[p.pid for p in psutil.Process().parents()]}
        try:
            self.user = psutil.Process().username()
        except psutil.Error:
            self.user = None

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
        if action == "terminate":
            gone, alive = psutil.wait_procs(done, timeout=5)
            for p in alive:
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
        return f"{action} applied to {root_name} (PID {root.pid})" + \
            (f" and {len(done) - 1} child process(es)" if len(done) > 1 else "")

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

    def _remember(self, nonce: str) -> None:
        self.seen.add(nonce)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(sorted(self.seen)[-5000:]))
