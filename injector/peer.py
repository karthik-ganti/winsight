"""Lab peer for the network faults: upload receiver, scan target and (home network only) flood sender.

Run it on ANOTHER machine of your own lab, then point the injector at it with --peer:

    python injector/peer.py                    # receiver only (uploads, scans)
    python injector/peer.py --allow-flood      # also sends packet floods on request (home LAN only)

Standard library only, so it runs on any machine with Python 3 (Windows or Linux) without the repo.

    TCP 9500  receiver: accepts connections and discards everything it reads (uploads)
    TCP 9501  flood control: the machine under test asks for a flood AT ITSELF; the flood stops when
              that connection closes or after ramp + hold + 15 s, whichever comes first
    UDP 9502  (on the machine under test) a closed port the flood is aimed at

Safety: a flood is only ever sent back to the address that asked for it, only to a private
(RFC 1918) address, never from a cloud VM (AWS forbids flooding, even of your own instances),
and only with --allow-flood.
"""
import argparse
import ipaddress
import json
import os
import socket
import threading
import time
import urllib.request

SINK_PORT, CONTROL_PORT, FLOOD_PORT = 9500, 9501, 9502
MAX_PPS = 60_000


def on_cloud_vm(timeout: float = 1.0) -> bool:
    """True on AWS / Azure / GCP: their instance metadata service answers at 169.254.169.254."""
    for url, hdr in (("http://169.254.169.254/latest/meta-data/", {}),
                     ("http://169.254.169.254/metadata/instance?api-version=2021-02-01", {"Metadata": "true"}),
                     ("http://169.254.169.254/computeMetadata/v1/", {"Metadata-Flavor": "Google"})):
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=timeout)
            return True
        except urllib.error.HTTPError:
            return True  # something answered (e.g. 401 for IMDSv2 without a token)
        except Exception:
            continue
    return False


def flood_allowed(target: str, allow: bool) -> tuple[bool, str]:
    if not allow:
        return False, "flood disabled (start the peer with --allow-flood, on your home network only)"
    try:
        ip = ipaddress.ip_address(target)
    except ValueError:
        return False, "bad address"
    if not ip.is_private or ip.is_loopback:
        return False, f"{target} is not a private LAN address"
    if on_cloud_vm():
        return False, "this peer runs on a cloud VM: flooding is not allowed there"
    return True, "ok"


def _sink_client(conn: socket.socket) -> None:
    with conn:
        conn.settimeout(120)
        try:
            while conn.recv(1 << 20):
                pass
        except OSError:
            pass


def serve_sink(stop: threading.Event, port: int = SINK_PORT) -> None:
    srv = socket.create_server(("", port), backlog=64)
    srv.settimeout(1.0)
    while not stop.is_set():
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        threading.Thread(target=_sink_client, args=(conn,), daemon=True).start()


def flood(target: str, pps: float, ramp: float, hold: float, alive, size: int = 96, port: int = FLOOD_PORT) -> int:
    """Send small UDP packets to target:port, ramping up to `pps`, while alive() is true."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    payload = os.urandom(size)
    t0 = time.monotonic()
    end = t0 + ramp + hold + 15
    sent, batch = 0, 50
    next_t = t0
    while time.monotonic() < end and alive():
        rate = max(200.0, min(pps, MAX_PPS) * min(1.0, (time.monotonic() - t0) / max(ramp, 1)))
        for _ in range(batch):
            try:
                s.sendto(payload, (target, port))
                sent += 1
            except OSError:
                pass
        next_t += batch / rate
        delay = next_t - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -1:
            next_t = time.monotonic()  # cannot keep up: do not burst to catch up
    s.close()
    return sent


def _control_client(conn: socket.socket, addr, allow: bool) -> None:
    with conn:
        try:
            conn.settimeout(10)
            req = json.loads(conn.makefile().readline() or "{}")
            ok, why = flood_allowed(addr[0], allow)
            conn.sendall((json.dumps({"ok": ok, "detail": why}) + "\n").encode())
            if not ok:
                return
            conn.settimeout(None)
            closed = threading.Event()

            def watch():  # the requester holds the connection open; closing it stops the flood
                try:
                    conn.recv(1)
                except OSError:
                    pass
                closed.set()
            threading.Thread(target=watch, daemon=True).start()
            n = flood(addr[0], float(req.get("pps", 5000)), float(req.get("ramp", 60)),
                      float(req.get("hold", 60)), lambda: not closed.is_set())
            print(f"flood to {addr[0]} ended: {n} packets", flush=True)
        except (OSError, ValueError) as exc:
            print(f"control error from {addr[0]}: {exc}", flush=True)


def serve_control(stop: threading.Event, allow: bool, port: int = CONTROL_PORT) -> None:
    srv = socket.create_server(("", port), backlog=8)
    srv.settimeout(1.0)
    while not stop.is_set():
        try:
            conn, addr = srv.accept()
        except socket.timeout:
            continue
        threading.Thread(target=_control_client, args=(conn, addr, allow), daemon=True).start()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="peer", description=__doc__.split("\n")[0])
    ap.add_argument("--allow-flood", action="store_true", help="send floods on request (home LAN only)")
    args = ap.parse_args(argv)
    if args.allow_flood and on_cloud_vm():
        print("note: this is a cloud VM - flood requests will be refused")
    stop = threading.Event()
    threading.Thread(target=serve_sink, args=(stop,), daemon=True).start()
    threading.Thread(target=serve_control, args=(stop, args.allow_flood), daemon=True).start()
    print(f"peer ready: receiver tcp/{SINK_PORT}, flood control tcp/{CONTROL_PORT} "
          f"(floods {'allowed on private LAN' if args.allow_flood else 'disabled'}). Ctrl+C to stop.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
