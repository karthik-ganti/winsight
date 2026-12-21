"""A custom machine id must replace the hostname everywhere (borrowed PCs stay anonymous)."""
import argparse

import pytest

from agent import autostart, cloud, main


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setattr(main.socket, "gethostname", lambda: "OWNER-PC")


def test_machine_id_validation():
    assert main.machine_id_arg("laptop2") == "laptop2"
    for bad in ("", "a b", "../x", "x" * 41, "-lead"):
        with pytest.raises(argparse.ArgumentTypeError):
            main.machine_id_arg(bad)


def test_reported_hostname(host):
    assert main.reported_hostname("laptop2") == "laptop2"
    assert main.reported_hostname("owner-pc") == "OWNER-PC"   # default id: real hostname kept
    assert main.reported_hostname(None) == "OWNER-PC"


def test_meta_hides_hostname(host):
    meta = {r["key"]: r["value"] for r in main.machine_meta("laptop2", "run", {})}
    assert meta["hostname"] == "laptop2"
    assert "OWNER" not in str(meta)


def test_enroll_sends_machine_id(host, monkeypatch, tmp_path):
    sent = {}

    class Resp:
        status_code = 201
        def json(self):
            return {"device_id": "d1", "device_secret": "s", "command_public_key": "k"}

    def post(url, json, timeout):
        sent.update(json)
        return Resp()

    monkeypatch.setattr(cloud.requests, "post", post)
    main.enroll_main(["--server", "https://x", "--code", "C", "--config", str(tmp_path / "c.json"),
                      "--machine-id", "laptop2"])
    assert sent["hostname"] == "laptop2"


def test_install_passes_machine_id(tmp_path):
    autostart.autostart_main(["install", "--no-start", "--machine-id", "laptop2",
                              "--startup-dir", str(tmp_path)])
    vbs = (tmp_path / autostart.LAUNCHER_NAME).read_text(encoding="utf-8")
    assert "--machine-id laptop2" in vbs
    autostart.autostart_main(["install", "--no-start", "--startup-dir", str(tmp_path)])
    assert "--machine-id" not in (tmp_path / autostart.LAUNCHER_NAME).read_text(encoding="utf-8")


def test_frozen_defaults_are_json_safe(monkeypatch, tmp_path):
    """The installed agent stores its settings as JSON in the run metadata."""
    import json
    from agent import paths
    monkeypatch.setattr(paths, "FROZEN", True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    defaults = {"out": str(paths.default_out()), "models": str(paths.default_models()),
                "cloud": str(paths.default_cloud_config()), "log": paths.default_log_file()}
    json.dumps(defaults)
    assert isinstance(paths.default_log_file(), str)


def test_heartbeat_file_busy_does_not_crash(tmp_path, monkeypatch):
    """A reader holding agent.heartbeat open made os.replace fail and stopped the agent (0.7.0)."""
    import os

    from agent import main as agent_main
    calls = []

    def busy_replace(src, dst):
        calls.append(dst)
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(os, "replace", busy_replace)
    monkeypatch.setattr(agent_main.time, "sleep", lambda s: None)
    agent_main._write_heartbeat(tmp_path / "agent.heartbeat", "m", "r", tmp_path / "x.db")
    assert len(calls) == 5  # retried, then skipped without raising
