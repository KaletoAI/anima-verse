"""Moving scenery that is no prop (Paket 6): viaducts, train lines and flight paths.

One row = one object: ``kind``, the canonical ``spec`` of its module
(app/core/viaduct.py, app/core/flight.py) and a label. The worldmap carries the finished geometry
(:func:`viaduct_rows`, :func:`flight_rows`), never fogged like every decoration of the world plane.
"""
from __future__ import annotations

import json
import secrets
import threading
from typing import Any, Dict, List, Optional, Tuple

from app.core.db import get_connection, transaction
from app.core.timeutils import utc_now_iso

#: kind -> (id prefix, how a message names it, the most of them in one world).
KINDS: Dict[str, Tuple[str, str, int]] = {"viaduct": ("via", "viaduct", 20), "train_line": ("trn", "train line", 40),
                                          "flight_path": ("fly", "flight path", 40)}
MAX_LABEL = 60

_generation_lock = threading.Lock()
_generation = 0
_cache: Tuple[Any, List[Dict[str, Any]]] = (None, [])
_flight_cache: Tuple[Any, List[Dict[str, Any]]] = (None, [])


def scenery_generation() -> int:
    with _generation_lock:
        return _generation


def _bump_scenery_generation() -> None:
    global _generation
    with _generation_lock:
        _generation += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


def new_id(kind: str) -> str:
    return f"{KINDS[kind][0]}_{secrets.token_hex(4)}"


def _row(r: Any) -> Dict[str, Any]:
    return {"id": r[0], "kind": r[1], "label": r[3] or "", "spec": json.loads(r[2])}


def list_scenery(kind: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = get_connection().execute("SELECT id, kind, spec, label FROM scenery ORDER BY created_at ASC, rowid ASC").fetchall()
    return [row for row in map(_row, rows) if kind is None or row["kind"] == kind]


def get_scenery(ident: str) -> Optional[Dict[str, Any]]:
    r = get_connection().execute("SELECT id, kind, spec, label FROM scenery WHERE id=?", (str(ident or "").strip(),)).fetchone()
    return _row(r) if r else None


def lines_of(vid: str) -> List[Dict[str, Any]]:
    """The train lines on one viaduct."""
    return [r for r in list_scenery("train_line") if r["spec"]["viaduct_id"] == vid]


def check(kind: str, spec: Any, ident: Optional[str] = None) -> Dict[str, Any]:
    """The canonical spec, checked against the other rows too; ValueError with the reason."""
    from app.core import flight, motion_props, viaduct
    if kind == "flight_path":
        out = flight.check_flight(spec)
        if out["screen"] and (motion_props.of_prop(out["screen"]) or ("",))[0] != "screen":
            raise ValueError(f"{out['screen']!r} is no screen — create_screen makes one, find_props lists them")
        return out
    if kind == "viaduct":
        out = viaduct.check_viaduct(spec)
        for line in lines_of(ident) if ident else []:
            if line["spec"]["track"] > out["track_count"]:
                raise ValueError(f"train line {line['id']} runs on track 2 — move or delete it before the second track goes")
        return out
    if kind != "train_line":
        raise ValueError(f"unknown scenery kind {kind!r}")
    out = viaduct.check_train(spec)
    under = get_scenery(out["viaduct_id"])
    if under is None or under["kind"] != "viaduct":
        raise ValueError(f"no viaduct {out['viaduct_id']!r}")
    if out["track"] > under["spec"]["track_count"]:
        raise ValueError(f"viaduct {under['id']} has one track — 'track' must be 1")
    for line in lines_of(under["id"]):
        if line["id"] != ident and line["spec"]["track"] == out["track"]:
            raise ValueError(f"train line {line['id']} already runs on track {out['track']} of {under['id']} — one line per track"
                             + ("" if under["spec"]["track_count"] == 2 else " (track_count 2 gives a second one)"))
    return out


def save_scenery(row: Dict[str, Any], must_exist: bool = False) -> Dict[str, Any]:
    """Create or replace one row (the kind never changes). ``must_exist``: a removed row raises ``bulk_edit.GoneError``."""
    kind = str(row.get("kind") or "")
    ident = str(row.get("id") or "").strip()
    spec = check(kind, row.get("spec"), ident or None)
    ident = ident or new_id(kind)
    label = str(row.get("label") or "").strip()[:MAX_LABEL]
    now, blob = utc_now_iso("microseconds"), json.dumps(spec, sort_keys=True)
    _prefix, name, most = KINDS[kind]
    with transaction() as conn:
        known = conn.execute("SELECT kind FROM scenery WHERE id=?", (ident,)).fetchone()
        if known is None:
            if must_exist:
                from app.core.bulk_edit import GoneError
                raise GoneError(name)
            if int(conn.execute("SELECT COUNT(*) FROM scenery WHERE kind=?", (kind,)).fetchone()[0]) >= most:
                raise ValueError(f"at most {most} {name}s per world")
            conn.execute("INSERT INTO scenery (id, kind, spec, label, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (ident, kind, blob, label, now, now))
        elif known[0] != kind:
            raise ValueError(f"{ident} is no {name}")
        else:
            conn.execute("UPDATE scenery SET spec=?, label=?, updated_at=? WHERE id=?", (blob, label, now, ident))
    _bump_scenery_generation()
    return {"id": ident, "kind": kind, "label": label, "spec": spec}


def delete_scenery(ident: str, with_lines: bool = False) -> bool:
    """Remove one row. A viaduct with train lines is refused, or takes them along with ``with_lines``."""
    ident = str(ident or "").strip()
    lines = lines_of(ident)
    if lines and not with_lines:
        raise ValueError(f"trains still run on {ident}: {', '.join(l['id'] for l in lines)} — delete them first")
    with transaction() as conn:
        for line in lines:
            conn.execute("DELETE FROM scenery WHERE id=?", (line["id"],))
        deleted = conn.execute("DELETE FROM scenery WHERE id=?", (ident,)).rowcount > 0
    if deleted:
        _bump_scenery_generation()
    return deleted


def pillar_boxes() -> List[Dict[str, Any]]:
    """The walk-blocker boxes of every viaduct."""
    from app.core import viaduct
    return [box for row in list_scenery("viaduct") for box in viaduct.pillar_boxes(row["id"], row["spec"])]


def viaduct_rows() -> List[Dict[str, Any]]:
    """The worldmap's ``viaducts`` block; empty without one. Cached per database, scenery and ground."""
    global _cache
    from app.core import heightfield, viaduct
    from app.core.db import get_db_path
    # The deck level reads the ground, so its generation belongs to the key.
    key = (str(get_db_path()), scenery_generation(), heightfield.generation())
    cached = _cache
    if cached[0] == key:
        return cached[1]
    rows = list_scenery()
    lines = [r for r in rows if r["kind"] == "train_line"]
    out = [viaduct.payload(r["id"], r["spec"], [(l["id"], l["spec"]) for l in lines if l["spec"]["viaduct_id"] == r["id"]])
           for r in rows if r["kind"] == "viaduct"]
    _cache = (key, out)
    return out


def flight_rows() -> List[Dict[str, Any]]:
    """The worldmap's ``flights`` block; empty without one. Cached like the viaducts, plus the prop library (a blimp's screen)."""
    global _flight_cache
    from app.core import flight, heightfield
    from app.core.db import get_db_path
    from app.core.scene_recipe import prop_lib_token
    key = (str(get_db_path()), scenery_generation(), heightfield.generation(), prop_lib_token())
    cached = _flight_cache
    if cached[0] == key:
        return cached[1]
    out = [flight.payload(r["id"], r["spec"]) for r in list_scenery("flight_path")]
    _flight_cache = (key, out)
    return out
