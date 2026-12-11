"""Windows event log collector (System, Application, optionally Security).

Only records written after the agent starts are collected. Each poll reads
records with EventRecordID greater than the last one seen per channel.
"""
import logging
import xml.etree.ElementTree as ET
from datetime import datetime

import win32evtlog

log = logging.getLogger(__name__)
NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
MAX_PER_POLL = 2000


class EventLogCollector:
    table = "events"

    def __init__(self, channels=("System", "Application"), with_messages: bool = True):
        self.with_messages = with_messages
        self._last: dict[str, int] = {}
        self._publishers: dict[str, object] = {}
        for ch in channels:
            try:
                self._last[ch] = _latest_record_id(ch)
            except Exception as exc:  # e.g. Security without admin rights
                log.warning("Event channel %s unavailable: %s", ch, exc)

    @property
    def channels(self) -> list[str]:
        return list(self._last)

    def sample(self) -> dict[str, list[dict]]:
        rows: list[dict] = []
        for ch, last in self._last.items():
            try:
                rows.extend(self._read_new(ch, last))
            except Exception as exc:
                log.warning("Reading %s failed: %s", ch, exc)
        return {self.table: rows}

    def _read_new(self, channel: str, last: int) -> list[dict]:
        query = f"*[System[EventRecordID > {last}]]"
        h = win32evtlog.EvtQuery(channel, win32evtlog.EvtQueryForwardDirection, query)
        rows: list[dict] = []
        while len(rows) < MAX_PER_POLL:
            batch = win32evtlog.EvtNext(h, 64)
            if not batch:
                break
            for ev in batch:
                row = self._parse(channel, ev)
                rows.append(row)
                self._last[channel] = max(self._last[channel], row["record_id"])
        return rows

    def _parse(self, channel: str, ev) -> dict:
        root = ET.fromstring(win32evtlog.EvtRender(ev, win32evtlog.EvtRenderEventXml))
        sys_ = root.find("e:System", NS)

        def text(tag, default=None):
            el = sys_.find(f"e:{tag}", NS)
            return el.text if el is not None and el.text is not None else default

        provider_el = sys_.find("e:Provider", NS)
        provider = provider_el.get("Name") if provider_el is not None else None
        time_el = sys_.find("e:TimeCreated", NS)
        exec_el = sys_.find("e:Execution", NS)
        return {
            "ts": _parse_time(time_el.get("SystemTime")) if time_el is not None else None,
            "channel": channel,
            "record_id": int(text("EventRecordID", 0)),
            "provider": provider,
            "event_id": int(text("EventID", 0)),
            "level": int(text("Level", 0)),
            "task": int(text("Task", 0)),
            "pid": int(exec_el.get("ProcessID")) if exec_el is not None and exec_el.get("ProcessID") else None,
            "message": self._message(provider, ev) if self.with_messages else None,
        }

    def _message(self, provider: str | None, ev) -> str | None:
        if not provider:
            return None
        if provider not in self._publishers:
            try:
                self._publishers[provider] = win32evtlog.EvtOpenPublisherMetadata(provider)
            except Exception:
                self._publishers[provider] = None
        meta = self._publishers[provider]
        if meta is None:
            return None
        try:
            msg = win32evtlog.EvtFormatMessage(meta, ev, win32evtlog.EvtFormatMessageEvent)
            return " ".join(msg.split())[:1000]
        except Exception:
            return None

    def close(self) -> None:
        pass


def _latest_record_id(channel: str) -> int:
    h = win32evtlog.EvtQuery(channel, win32evtlog.EvtQueryReverseDirection, "*")
    batch = win32evtlog.EvtNext(h, 1)
    if not batch:
        return 0
    root = ET.fromstring(win32evtlog.EvtRender(batch[0], win32evtlog.EvtRenderEventXml))
    return int(root.find("e:System/e:EventRecordID", NS).text)


def _parse_time(s: str) -> float:
    # e.g. 2026-12-11T11:16:03.9187557Z  (7 fractional digits -> trim to 6)
    s = s.rstrip("Z")
    if "." in s:
        head, frac = s.split(".")
        s = f"{head}.{frac[:6]}"
    return datetime.fromisoformat(s + "+00:00").timestamp()
