"""Thin wrapper around Windows Performance Data Helper (PDH) counters."""
import logging

import win32pdh

log = logging.getLogger(__name__)


class PdhQuery:
    """Collects a fixed set of English-named PDH counters.

    Counters that do not exist on a machine are skipped (value None) so the agent
    runs on any Windows 10/11 install regardless of locale.
    """

    def __init__(self, counters: dict[str, str]):
        self._query = win32pdh.OpenQuery()
        self._handles: dict[str, int] = {}
        for key, path in counters.items():
            try:
                self._handles[key] = win32pdh.AddEnglishCounter(self._query, path)
            except Exception as exc:  # counter missing on this machine
                log.warning("PDH counter unavailable: %s (%s)", path, exc)
        self._keys = list(counters)
        win32pdh.CollectQueryData(self._query)  # rate counters need a first sample

    def sample(self) -> dict[str, float | None]:
        win32pdh.CollectQueryData(self._query)
        out: dict[str, float | None] = {k: None for k in self._keys}
        for key, h in self._handles.items():
            try:
                out[key] = win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_DOUBLE)[1]
            except Exception:
                out[key] = None  # e.g. PDH_CALC_NEGATIVE_VALUE on counter wrap
        return out

    def close(self) -> None:
        win32pdh.CloseQuery(self._query)
