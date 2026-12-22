"""Agent-side safety layer: request signing, command signing and the action executor.

These tests start harmless `python -c "sleep"` child processes as targets; nothing else on
the machine is touched (protected-process tests only *check*, they never act).
"""
import subprocess
import sys
import time
import uuid

import psutil
import pytest

from agent.actions import ActionExecutor
from agent.programs import PROTECTED
from protocol import (REPLAY_WINDOW_S, new_private_key, public_key_pem, request_signature,
                      sign_command, verify_request)

DEVICE = "dev-123"


# ---------------------------------------------------------------- helpers --
@pytest.fixture()
def key():
    return new_private_key()


@pytest.fixture()
def executor(key, tmp_path):
    return ActionExecutor(DEVICE, public_key_pem(key), tmp_path / "nonces.json", settle_s=0)


@pytest.fixture()
def sleeper():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    proc = _wait_proc(p.pid)
    yield proc
    try:
        proc.kill()
    except psutil.Error:
        pass
    p.wait(timeout=10)


def _wait_proc(pid: int) -> psutil.Process:
    proc = psutil.Process(pid)
    deadline = time.time() + 10
    while time.time() < deadline and proc.status() == psutil.STATUS_ZOMBIE:
        time.sleep(0.1)
    return proc


def command(key, action="suspend", pid=None, name=None, create_time=None, device=DEVICE,
            expires_in=300, tree=False, nonce=None):
    payload = {"id": str(uuid.uuid4()), "device_id": device, "action": action,
               "target": {"pid": pid, "name": name, "create_time": create_time, "tree": tree},
               "nonce": nonce or uuid.uuid4().hex, "expires_at": time.time() + expires_in}
    return {"payload": payload, "signature": sign_command(key, payload)}


def target_cmd(key, proc: psutil.Process, action="suspend", **kw):
    return command(key, action, proc.pid, proc.name(), proc.create_time(), **kw)


# ------------------------------------------------------- request signing --
def test_request_signature_roundtrip_and_tamper():
    ts = str(int(time.time()))
    sig = request_signature("s3cret", "POST", "/api/agent/heartbeat", ts, b'{"a":1}')
    assert verify_request("s3cret", "POST", "/api/agent/heartbeat", ts, b'{"a":1}', sig)
    assert not verify_request("s3cret", "POST", "/api/agent/heartbeat", ts, b'{"a":2}', sig)
    assert not verify_request("s3cret", "POST", "/api/agent/incidents", ts, b'{"a":1}', sig)
    assert not verify_request("other", "POST", "/api/agent/heartbeat", ts, b'{"a":1}', sig)


def test_request_signature_replay_window():
    old = str(int(time.time()) - REPLAY_WINDOW_S - 5)
    sig = request_signature("s3cret", "POST", "/p", old, b"")
    assert not verify_request("s3cret", "POST", "/p", old, b"", sig)
    assert not verify_request("s3cret", "POST", "/p", "not-a-number", b"", sig)


# ------------------------------------------------------ command checks ----
def test_valid_command_suspends_and_resumes(key, executor, sleeper):
    r = executor.handle(target_cmd(key, sleeper, "suspend"))
    assert r["status"] == "succeeded", r
    assert sleeper.status() == psutil.STATUS_STOPPED
    r = executor.handle(target_cmd(key, sleeper, "resume"))
    assert r["status"] == "succeeded", r
    assert sleeper.status() != psutil.STATUS_STOPPED


def test_forged_or_tampered_command_rejected(key, executor, sleeper):
    cmd = target_cmd(key, sleeper, "suspend")
    cmd["payload"]["action"] = "terminate"  # changed after signing
    assert executor.handle(cmd) == {"status": "rejected", "detail": "bad signature"}
    forged = target_cmd(new_private_key(), sleeper, "terminate")  # signed by someone else
    assert executor.handle(forged)["detail"] == "bad signature"
    assert sleeper.is_running()


def test_wrong_device_expired_and_unknown_action(key, executor, sleeper):
    assert executor.handle(target_cmd(key, sleeper, device="other"))["detail"] == "addressed to another device"
    assert executor.handle(target_cmd(key, sleeper, expires_in=-1))["detail"] == "expired"
    assert executor.handle(target_cmd(key, sleeper, "format_disk"))["detail"] == "action not allowed"


def test_replayed_nonce_rejected_even_after_restart(key, executor, sleeper, tmp_path):
    cmd = target_cmd(key, sleeper, "lower_priority", nonce="fixed-nonce")
    assert executor.handle(cmd)["status"] == "succeeded"
    assert executor.handle(cmd)["detail"] == "replayed"
    restarted = ActionExecutor(DEVICE, public_key_pem(key), tmp_path / "nonces.json", settle_s=0)
    assert restarted.handle(cmd)["detail"] == "replayed"


def test_protected_processes_refused(key, executor):
    me = psutil.Process()
    assert "protected" in executor.handle(target_cmd(key, me, "terminate"))["detail"]
    parent = me.parent()
    if parent is not None:
        assert "protected" in executor.handle(target_cmd(key, parent, "terminate"))["detail"]
    for name in ("explorer.exe", "lsass.exe", "svchost.exe"):
        proc = next((p for p in psutil.process_iter(["name"]) if p.info["name"] and
                     p.info["name"].lower() == name), None)
        if proc is None:
            continue
        ok, why = executor.check_target({"pid": proc.pid, "name": name})
        assert not ok, f"{name} was not refused"
    ok, why = executor.check_target({"pid": 4, "name": "System"})
    assert not ok


def test_pid_reuse_and_name_mismatch_refused(key, executor, sleeper):
    cmd = command(key, "terminate", sleeper.pid, "notepad.exe", sleeper.create_time())
    assert executor.handle(cmd)["detail"] == "PID now belongs to a different program"
    cmd = command(key, "terminate", sleeper.pid, sleeper.name(), sleeper.create_time() - 3600)
    assert executor.handle(cmd)["detail"] == "PID was reused by a newer process"
    assert sleeper.is_running()


def test_missing_process(key, executor):
    assert executor.handle(command(key, "terminate", 999_999_999, "x.exe"))["detail"].startswith("process not found")


def test_system_processes_explain_administrator_rights(executor):
    """A SYSTEM service (svchost) is refused with the reason, not "process not found"."""
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != "svchost.exe":
            continue
        try:
            p.username()
            continue  # a user-session svchost; we want one owned by SYSTEM
        except psutil.AccessDenied:
            pass
        except psutil.Error:
            continue
        ok, why = executor.check_target({"pid": p.pid, "name": "svchost.exe", "create_time": p.create_time()})
        assert not ok and "protected" in why and "not found" not in why
        break
    # a non-protected program run by SYSTEM: the administrator-rights explanation
    for p in psutil.process_iter(["name"]):
        name = (p.info["name"] or "")
        if not name or name.lower() in PROTECTED or p.pid <= 4:
            continue
        try:
            p.username()
            continue
        except psutil.AccessDenied:
            pass
        except psutil.Error:
            continue
        ok, why = executor.check_target({"pid": p.pid, "name": name})
        if why.startswith("process not found"):
            continue  # exited meanwhile
        assert not ok and "administrator" in why, why
        break


def test_terminate_tree(key, executor):
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)")
    p = subprocess.Popen([sys.executable, "-c", code])
    try:
        root = _wait_proc(p.pid)
        deadline = time.time() + 15
        while time.time() < deadline and not root.children(recursive=True):
            time.sleep(0.2)
        kids = root.children(recursive=True)
        assert kids, "child process did not start"
        r = executor.handle(target_cmd(key, root, "terminate", tree=True))
        assert r["status"] == "succeeded", r
        assert "child process" in r["detail"]
        gone, alive = psutil.wait_procs([root, *kids], timeout=10)
        assert not alive
    finally:
        try:
            for proc in psutil.Process(p.pid).children(recursive=True):
                proc.kill()
        except psutil.Error:
            pass
        p.kill()
        p.wait(timeout=10)


def test_recovery_is_reported(key, tmp_path, sleeper):
    states = iter([{"state": "incident"}, {"state": "ok"}])
    ex = ActionExecutor(DEVICE, public_key_pem(key), tmp_path / "n.json",
                        recovery_probe=lambda: next(states), settle_s=0)
    r = ex.handle(target_cmd(key, sleeper, "lower_priority"))
    assert r["status"] == "succeeded" and r["recovered"] is True


def test_suspended_processes_stay_listed_until_resumed(key, executor, sleeper, tmp_path):
    assert executor.handle(target_cmd(key, sleeper, "suspend"))["status"] == "succeeded"
    listed = executor.suspended_list()
    assert [p["pid"] for p in listed] == [sleeper.pid]
    # survives an agent restart
    again = ActionExecutor(DEVICE, public_key_pem(key), tmp_path / "nonces.json", settle_s=0)
    assert [p["pid"] for p in again.suspended_list()] == [sleeper.pid]
    assert executor.handle(target_cmd(key, sleeper, "resume"))["status"] == "succeeded"
    assert executor.suspended_list() == []


def test_suspended_entry_dropped_when_process_exits(key, executor, sleeper):
    executor.handle(target_cmd(key, sleeper, "suspend"))
    sleeper.kill()
    sleeper.wait(timeout=10)
    assert executor.suspended_list() == []


def test_worker_pool_is_paused_whole_and_listed_once(key, executor):
    """Suspend on the parent of a worker pool (python.exe started by python.exe) always takes the
    workers too, even when the request did not ask for them (older phone apps), and the paused list
    shows one row for the program, not one per worker."""
    code = ("import subprocess, sys, time; "
            "[subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']) for _ in range(3)]; "
            "time.sleep(120)")
    p = subprocess.Popen([sys.executable, "-c", code])
    try:
        root = _wait_proc(p.pid)
        deadline = time.time() + 15
        while time.time() < deadline and len(root.children(recursive=True)) < 3:
            time.sleep(0.2)
        kids = root.children(recursive=True)
        assert len(kids) >= 3, "workers did not start"
        r = executor.handle(target_cmd(key, root, "suspend", tree=False))
        assert r["status"] == "succeeded" and "child process" in r["detail"], r
        assert all(k.status() == psutil.STATUS_STOPPED for k in kids)
        listed = executor.suspended_list()
        assert len(listed) == 1 and listed[0]["pid"] == root.pid
        assert listed[0]["count"] == 1 + len(kids) and listed[0]["tree"] is True
        r = executor.handle(target_cmd(key, root, "resume", tree=False))
        assert r["status"] == "succeeded"
        assert all(k.status() != psutil.STATUS_STOPPED for k in kids)
        assert executor.suspended_list() == []
    finally:
        try:
            for proc in psutil.Process(p.pid).children(recursive=True):
                proc.kill()
        except psutil.Error:
            pass
        p.kill()
        p.wait(timeout=10)
