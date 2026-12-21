"""Native messaging host: the link between the WinSight browser extension and the agent.

Chrome and Edge start this program when the extension connects ("native messaging") and talk
to it over stdin/stdout: every message is a 4-byte little-endian length followed by UTF-8 JSON.
The agent never opens a network port, so the two exchange files in %LOCALAPPDATA%\\WinSight\\browser,
named after this helper's process id (one helper per browser profile):

    <key>.tabs.json        written here   tabs, their sites and renderer process ids (every 5 s)
    <key>.usage.json       written by the agent   per-tab CPU / memory, relayed to the popup
    <key>.cmd-<id>.json    written by the agent   close / discard a tab
    <key>.res-<id>.json    written here   the extension's answer to that command

The helper ends when the browser closes the connection (browser exits or extension removed).
Nothing may be printed to stdout except protocol messages, so logging goes to a file.
"""
import json
import logging
import os
import struct
import sys
import threading
import time
from pathlib import Path

from agent import paths
from agent.browser import browser_family

SNAPSHOT_EVERY_S = 5.0
POLL_S = 0.5
MAX_MESSAGE = 4 * 1024 * 1024  # Chrome's limit towards the host is 64 MB; tabs never come close
log = logging.getLogger("agent.browser_host")


def encode(obj: dict) -> bytes:
    data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return struct.pack("<I", len(data)) + data


def read_message(stream) -> dict | None:
    """One message from the browser, or None when the connection is closed."""
    head = stream.read(4)
    if len(head) < 4:
        return None
    (n,) = struct.unpack("<I", head)
    if n > MAX_MESSAGE:
        raise ValueError(f"message too large ({n} bytes)")
    data = stream.read(n)
    if len(data) < n:
        return None
    return json.loads(data.decode("utf-8"))


def write_json(path: Path, obj: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, path)


def find_browser() -> tuple[str | None, int | None]:
    """The browser that started us (Chrome starts the host through cmd.exe)."""
    try:
        import psutil
        for p in psutil.Process().parents():
            fam = browser_family(p.name())
            if fam:
                return fam, p.pid
    except Exception:  # noqa: BLE001 - psutil missing or access denied: still useful without it
        pass
    return None, None


class Host:
    def __init__(self, inp, out, directory: Path, key: str | None = None):
        self.inp, self.out = inp, out
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.browser, self.browser_pid = find_browser()
        self.key = key or f"{(self.browser or 'browser').lower()}-{os.getpid()}"
        self.stop = threading.Event()
        self._out_lock = threading.Lock()
        self._usage_mtime = 0.0

    @property
    def tabs_file(self) -> Path:
        return self.dir / f"{self.key}.tabs.json"

    def send(self, obj: dict) -> None:
        with self._out_lock:
            self.out.write(encode(obj))
            self.out.flush()

    def on_message(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "snapshot":
            write_json(self.tabs_file, {**msg, "browser": self.browser, "browser_pid": self.browser_pid,
                                        "host_pid": os.getpid(), "key": self.key, "received": time.time()})
        elif kind == "result" and msg.get("id"):
            write_json(self.dir / f"{self.key}.res-{_safe_id(msg['id'])}.json", msg)

    def reader(self) -> None:
        try:
            while not self.stop.is_set():
                msg = read_message(self.inp)
                if msg is None:
                    break
                try:
                    self.on_message(msg)
                except Exception:  # noqa: BLE001 - one bad message must not end the link
                    log.exception("could not handle %s", msg.get("type"))
        except Exception:  # noqa: BLE001
            log.exception("reading from the browser failed")
        finally:
            self.stop.set()

    def pump(self) -> None:
        """Ask for a snapshot every few seconds; forward commands and usage from the agent."""
        next_snapshot = 0.0
        while not self.stop.is_set():
            now = time.time()
            if now >= next_snapshot:
                self.send({"type": "snapshot"})
                next_snapshot = now + SNAPSHOT_EVERY_S
            for f in sorted(self.dir.glob(f"{self.key}.cmd-*.json")):
                try:
                    cmd = json.loads(f.read_text(encoding="utf-8"))
                    f.unlink()
                except (OSError, ValueError):
                    continue
                self.send({**cmd, "type": "command"})
            usage = self.dir / f"{self.key}.usage.json"
            try:
                m = usage.stat().st_mtime
                if m != self._usage_mtime:
                    self._usage_mtime = m
                    self.send({**json.loads(usage.read_text(encoding="utf-8")), "type": "usage"})
            except (OSError, ValueError):
                pass
            self.stop.wait(POLL_S)

    def run(self) -> None:
        log.info("browser link started: %s (pid %s) key=%s", self.browser, self.browser_pid, self.key)
        t = threading.Thread(target=self.reader, name="reader", daemon=True)
        t.start()
        try:
            self.pump()
        except (OSError, ValueError):  # the browser closed the pipe
            pass
        finally:
            self.stop.set()
            for f in self.dir.glob(f"{self.key}.*"):
                try:
                    f.unlink()
                except OSError:
                    pass
            log.info("browser link closed")


def _safe_id(v) -> str:
    return "".join(ch for ch in str(v) if ch.isalnum() or ch in "-_")[:64]


def main(argv=None) -> int:
    d = paths.browser_dir()
    d.mkdir(parents=True, exist_ok=True)
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[RotatingFileHandler(d / "host.log", maxBytes=500_000, backupCount=1,
                                                      encoding="utf-8")])
    Host(sys.stdin.buffer, sys.stdout.buffer, d).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
