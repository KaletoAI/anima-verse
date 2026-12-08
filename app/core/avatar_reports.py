"""The stamp of each avatar's last ACCEPTED position report (plan E4, Task 6).

A foreign avatar reports only on events (contract § A15), so a client drawing it
needs more than the bare point: which report the row's ``pos`` is, and when it
was sent, to tell a new report from the same one polled again and to estimate a
velocity between two of them. ``POST /play/pos`` calls :func:`note` after it
wrote an accepted point; the world-map row carries :func:`row_block` as
``pos_report`` (§ A1.4).

* ``n`` counts the accepted reports per avatar (from 1, in this process).
* ``at_s`` is the TECHNICAL clock (``time.monotonic`` of the route), never the
  motion clock: a frozen world stops the motion clock, and two reports would
  then carry the same time (decision 10). Only differences mean anything.
* The block is answered only while the row's ``pos`` (2 places) is still the
  noted point — any other writer (admin move, journey, pool) makes it null
  without being told.

Process-local under one module lock, no DB access: after a server restart every
row answers null until the avatar reports again (the client then glides without
a velocity), and ``n`` starts at 1 again — the client identifies a report by the
pair (n, at_s).
"""
import threading
from typing import Any, Dict, Optional

_lock = threading.Lock()
#: name -> {"n", "at_s", "reason", "x", "z"} of the last accepted report.
_reports: Dict[str, Dict[str, Any]] = {}


def _key(pos: Dict[str, Any]) -> tuple:
    return (round(float(pos["x"]), 2), round(float(pos["z"]), 2))


def note(name: str, pos: Dict[str, Any], reason: str, at_s: float) -> None:
    """Note an accepted report of ``name`` at the written point ``pos``."""
    x, z = _key(pos)
    with _lock:
        prev = _reports.get(name)
        _reports[name] = {"n": (prev["n"] if prev else 0) + 1, "at_s": round(float(at_s), 3),
                          "reason": reason, "x": x, "z": z}


def row_block(name: str, pos: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """``{n, at_s, reason}`` when ``pos`` is still the noted point, else None."""
    if not pos:
        return None
    with _lock:
        entry = _reports.get(name)
    if entry is None:
        return None
    try:
        if _key(pos) != (entry["x"], entry["z"]):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return {"n": entry["n"], "at_s": entry["at_s"], "reason": entry["reason"]}


def forget(name: str) -> None:
    """Drop the stamp of ``name`` (its avatar was released: no client drives it)."""
    with _lock:
        _reports.pop(name, None)
