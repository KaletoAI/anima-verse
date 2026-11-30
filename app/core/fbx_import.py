"""The import inbox for FOREIGN animation files (core, route-free).

A user drops an FBX or BVH into ``shared/models/clips-inbox`` (``paths.get_clips_inbox_dir``)
or uploads it in the Poses tab; this module is everything that happens between
that file and a playable clip:

* :func:`inbox_entries` lists what is waiting, each with a :func:`probe_fbx`
  result — which skeleton family the file carries, whether it has fingers and
  whether it looks like a reference pose. The probe runs WITHOUT Blender: an
  FBX (binary or ASCII) keeps its node names as plain ASCII in the byte
  stream, so the printable runs are enough to recognise a rig. That keeps the
  listing instant and honest — an unknown rig is refused before a Blender run
  is ever started. BVH uses joint names from its text hierarchy and timing
  from its MOTION header; motion rows are never scanned.
* :func:`pair_suggestion` and :func:`rest_suggestion` propose what the two
  extra slots of the converter want: the partner file of a pair recording and
  a reference-pose export of the same rig.
* :func:`import_fbx` hands the files to ``app/blender/scripts/fbx_clip.py``
  (through :mod:`app.blender.runner`) and writes ``<kind>.fbx`` — or
  ``<kind>__a`` + ``<kind>__b`` for a pair — plus the ``<kind>.json`` sidecar
  into one of the two clip libraries.

TARGET: the LICENSED library is the default and the safe answer — a foreign
file is licensed material until its owner says otherwise. The free (tracked,
redistributable) library is reachable only by passing ``redistributable=True``
explicitly, which is the caller stating that the licence allows it.

The signature table below MIRRORS ``fbx_clip.SIGNATURES`` / ``BONE_MAPS`` on
purpose: that module imports ``bpy`` and can only be read inside Blender, so a
server-side probe cannot import it. A new family there needs a line here too.
"""
import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.blender import runner
from app.core import cmu_import
from app.core.animation_clips import (ALT_NAME_RE, ALT_SEPARATOR, CLIP_ROLES,
                                     ROLE_SEPARATOR, clip_entries, clip_role_gender,
                                     library_write_lock, reload_clip_caches,
                                     remove_stale_kind_files)
from app.core.clip_catalog import ClipKindExists, existing_kinds
from app.core.cmu_import import ClipImportError
from app.core.log import get_logger
from app.core.paths import (get_animation_clips_dir, get_clips_inbox_dir,
                            get_licensed_clips_dir)

logger = get_logger(__name__)

#: Foreign FBX/BVH sources; ASF/AMC uses the CMU catalog.
INBOX_EXTS = (".fbx", ".bvh")

#: Printable ASCII runs of at least three characters — an FBX node name.
_TOKEN_RE = re.compile(rb"[\x20-\x7e]{3,}")

#: How much of a file is read AT A TIME while it is scanned for node names. In
#: an animation export the skeleton stands long before the curves, so the FIRST
#: chunk classifies almost every file and the scan stops there. A SKINNED
#: character export is the exception — its mesh comes first and its armature
#: can sit past any cap — so a file the first chunk cannot classify is read on,
#: chunk by chunk, rather than declared unknown (2026-09-05). That is not
#: cosmetic: `import_fbx` refuses a reference pose whose rig family it does not
#: know, and a skinned T-pose export is exactly the file an admin reaches for.
#:
#: Reading in chunks is what keeps the price of that: an inbox file has no size
#: cap (a 300 MB export is normal), and the scan never holds more than a
#: handful of these chunks (the one just read plus the copy that carries the
#: overlap into it) and the bounded name set of :func:`_tokens` — the peak does
#: not grow with the file. Measured at a 64 KiB window in
#: ``scripts/smoke_fbx_import.py``: 262 KiB for a 2 MiB file, against 21 MiB
#: for the same file read in one remainder.
MAX_PROBE_BYTES = 32 * 1024 * 1024

#: A file whose name says "this is a pose, not a movement" — the reference
#: pose the converter can take the real bone twist from.
REST_MARKERS = ("tpose", "t-pose", "t_pose", "apose", "a-pose", "rest", "bind")


def _unity_humanoid_bones() -> Tuple[str, ...]:
    """The node names ``fbx_clip._unity_humanoid()`` maps — mirror of that
    table, without the ``bpy`` import that makes the original unreadable
    outside Blender."""
    names = [
        "Hips", "Spine", "Chest", "UpperChest", "Neck", "Head",
        "Left_Shoulder", "Left_UpperArm", "Left_LowerArm", "Left_Hand",
        "Right_Shoulder", "Right_UpperArm", "Right_LowerArm", "Right_Hand",
        "Left_UpperLeg", "Left_LowerLeg", "Left_Foot", "Left_Toes",
        "Right_UpperLeg", "Right_LowerLeg", "Right_Foot", "Right_Toes",
    ]
    for side in ("Left", "Right"):
        for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
            for part in ("Proximal", "Intermediate", "Distal"):
                names.append(f"{side}_{finger}{part}")
    return tuple(names)


def _mixamo_noprefix_bones() -> Tuple[str, ...]:
    """The node names ``fbx_clip._mixamo_noprefix()`` maps — the Mixamo bone
    names without the ``mixamorig:`` prefix (MocapOnline / MotusMan). The
    rig's ``Root``, ``hand_*_wep`` sockets and ``Leaf*Roll1`` twist helpers are
    deliberately absent: the converter discards them."""
    names = [
        "Hips", "Spine", "Spine1", "Spine2", "Neck", "Head",
        "LeftShoulder", "LeftArm", "LeftForeArm", "LeftHand",
        "RightShoulder", "RightArm", "RightForeArm", "RightHand",
        "LeftUpLeg", "LeftLeg", "LeftFoot", "LeftToeBase",
        "RightUpLeg", "RightLeg", "RightFoot", "RightToeBase",
        "LeftToe_End", "RightToe_End",
    ]
    for side in ("Left", "Right"):
        for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
            for n in (1, 2, 3, 4):
                names.append(f"{side}Hand{finger}{n}")
    return tuple(names)


def _soma_bones() -> Tuple[str, ...]:
    """Source names of the SOMA map specified for ``fbx_clip._soma()``.

    Non-thumb metacarpals are omitted; their second joint is the knuckle.
    """
    names = ["Hips", "Spine1", "Spine2", "Chest", "Neck1", "Head"]
    for side in ("Left", "Right"):
        names.extend(side + part for part in (
            "Shoulder", "Arm", "ForeArm", "Hand", "Leg", "Shin", "Foot",
            "ToeBase", "ToeEnd"))
        for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
            parts = ("1", "2", "3", "End") if finger == "Thumb" else ("2", "3", "4", "End")
            names.extend(side + "Hand" + finger + part for part in parts)
    return tuple(names)


def _meshy_biped_bones() -> Tuple[str, ...]:
    """The node names ``fbx_clip._meshy_biped()`` maps — Meshy AI's rigged
    biped. Mixamo's names except for the spine (numbered DOWNWARDS from the
    chest there, so ``Spine`` is the TOP segment) and a lowercase ``neck``.
    The rig's ``head_end`` and ``headfront`` are absent here for the same
    reason MotusMan's sockets are: the converter discards them."""
    return (
        "Hips", "Spine", "Spine01", "Spine02", "neck", "Head",
        "LeftShoulder", "LeftArm", "LeftForeArm", "LeftHand",
        "RightShoulder", "RightArm", "RightForeArm", "RightHand",
        "LeftUpLeg", "LeftLeg", "LeftFoot", "LeftToeBase",
        "RightUpLeg", "RightLeg", "RightFoot", "RightToeBase",
    )


def _autorig_pro_bones() -> Tuple[str, ...]:
    """The node names ``fbx_clip._autorig_pro()`` maps — a rig generated by
    Auto-Rig Pro, with ``.x``/``.l``/``.r`` side suffixes and ``*_stretch``
    limb names. The rig's ``Root`` null above the hips and its ``Jaw_ref.x`` /
    ``eyes_ref.x`` / ``eye_ref.L`` / ``eye_ref.R`` face controls are absent for
    the same reason MotusMan's sockets are: the converter discards them. There
    are three finger joints, not four — the rig carries no end sites."""
    names = [
        "root.x", "spine_01.x", "spine_02.x", "spine_03.x", "neck.x", "head.x",
        "shoulder.l", "arm_stretch.l", "forearm_stretch.l", "hand.l",
        "shoulder.r", "arm_stretch.r", "forearm_stretch.r", "hand.r",
        "thigh_stretch.l", "leg_stretch.l", "foot.l", "toes_01.l",
        "thigh_stretch.r", "leg_stretch.r", "foot.r", "toes_01.r",
    ]
    for side in ("l", "r"):
        for finger in ("thumb", "index", "middle", "ring", "pinky"):
            for n in (1, 2, 3):
                names.append(f"c_{finger}{n}.{side}")
    return tuple(names)


#: family → the node names that must ALL be present (mirror of
#: ``fbx_clip.SIGNATURES``; "auto" picks the first family that matches).
SIGNATURES: Dict[str, Tuple[str, ...]] = {
    "soma": ("Hips", "LeftShin", "LeftToeBase", "Neck2"),
    "unity-humanoid": ("Hips", "Left_UpperLeg", "Left_UpperArm", "Chest"),
    "mixamo-noprefix": ("Hips", "LeftUpLeg", "LeftForeArm", "Spine2"),
    # ``Spine02`` vs ``Spine2`` is the whole difference between the two
    # Mixamo-shaped families — neither spelling appears in the other rig, so
    # the order these are tried in does not matter.
    "meshy-biped": ("Hips", "LeftUpLeg", "LeftForeArm", "Spine02"),
    # The side suffixes and the "_stretch" limb names share no token with any
    # Mixamo-shaped rig, so the order among the families does not matter here
    # either.
    "autorig-pro": ("root.x", "spine_01.x", "arm_stretch.l",
                    "thigh_stretch.l"),
}

#: family → token fragments that DISQUALIFY it (mirror of
#: ``fbx_clip.EXCLUDE_PREFIXES``). The unprefixed Mixamo names are a substring
#: of the prefixed ones, so a plain Mixamo export must not be read as
#: "mixamo-noprefix".
EXCLUDE_FRAGMENTS: Dict[str, Tuple[str, ...]] = {
    "mixamo-noprefix": ("mixamorig:",),
}

#: family → every node name the bone map knows (mirror of ``fbx_clip.BONE_MAPS``),
#: used for the bone count and the finger check.
BONE_NAMES: Dict[str, Tuple[str, ...]] = {
    "soma": _soma_bones(),
    "unity-humanoid": _unity_humanoid_bones(),
    "mixamo-noprefix": _mixamo_noprefix_bones(),
    "meshy-biped": _meshy_biped_bones(),
    "autorig-pro": _autorig_pro_bones(),
}

#: family → node names that only exist when the rig has fingers.
FINGER_NAMES: Dict[str, Tuple[str, ...]] = {
    "soma": ("LeftHandIndex2", "RightHandIndex2"),
    "unity-humanoid": ("Left_IndexProximal", "Right_IndexProximal"),
    "mixamo-noprefix": ("LeftHandIndex1", "RightHandIndex1"),
    # The Meshy biped has no finger joints at all — listed explicitly so the
    # empty answer reads as "checked", not as "family forgotten".
    "meshy-biped": (),
    "autorig-pro": ("c_index1.l", "c_index1.r"),
}

#: absolute path → (mtime_ns, size, probe); a probe is pure file content, so
#: the mtime pair is a complete cache key. Keyed by the full path, not the
#: file name: two subfolders of the inbox may well hold a ``walk.fbx`` each.
_probe_cache: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}

#: Same key, same reasoning, for the take listing of a multi-take file.
_takes_cache: Dict[str, Tuple[int, int, List[Dict[str, Any]]]] = {}


def is_rest_name(name: str) -> bool:
    """Does the FILE NAME say "reference pose"? (tpose / t-pose / rest / bind)"""
    low = Path(name).stem.lower()
    return any(marker in low for marker in REST_MARKERS)


#: Bytes of the previous chunk re-scanned with the next one, so a node name
#: cut in half by the read boundary is still seen whole. Any FBX node name is
#: far shorter than this.
_TOKEN_OVERLAP = 256


#: Every node name any table asks about — a signature name, a mapped bone or a
#: finger root. Nothing else can change an answer, so nothing else is kept.
_KNOWN_NAMES = frozenset(
    name
    for table in (SIGNATURES, BONE_NAMES, FINGER_NAMES)
    for names in table.values()
    for name in names)

#: Every fragment that DISQUALIFIES a family, flattened. A token carrying one
#: is remembered as the bare fragment: :func:`_match_family` looks for the
#: fragment INSIDE a token, and a fragment is inside itself.
_KNOWN_FRAGMENTS: Tuple[str, ...] = tuple(sorted(
    {frag for frags in EXCLUDE_FRAGMENTS.values() for frag in frags}))


def _tokens(data: bytes) -> set:
    """The printable ASCII runs of a byte block that CAN matter — an FBX keeps
    its node names in the clear, so these are the candidate rig names.

    Everything no table mentions is dropped on the spot. That is what makes a
    chunked scan bounded: what survives a block is at most one entry per known
    name, never one per printable run in the file (a 300 MB binary carries
    millions of those, and the set alone would dwarf the file).
    """
    out = set()
    for m in _TOKEN_RE.finditer(data):
        token = m.group().decode("ascii", "ignore")
        if token in _KNOWN_NAMES:
            out.add(token)
        for frag in _KNOWN_FRAGMENTS:
            if frag in token:
                out.add(frag)
    return out


def _match_family(tokens: set) -> str:
    """The first signature fully present in ``tokens`` and not disqualified by
    a fragment, ``""`` when none matches."""
    for family, signature in SIGNATURES.items():
        if not all(name in tokens for name in signature):
            continue
        if any(frag in tok for frag in EXCLUDE_FRAGMENTS.get(family, ()) for tok in tokens):
            continue
        return family
    return ""


#: FBX keeps time in these ticks per second — Kaydara's own unit, constant
#: across every binary version of the format.
_FBX_TICKS_PER_S = 46186158000

#: Node header layout: 64-bit offsets from version 7500, 32-bit before it.
_HDR_WIDE = struct.Struct("<QQQ")
_HDR_NARROW = struct.Struct("<III")


class FbxReadError(ValueError):
    """The FBX node tree or BVH header is invalid."""


def bvh_header(path: Path) -> Dict[str, Any]:
    """Read hierarchy names and timing line by line, stopping before motion.

    Binary line iteration avoids decoding or parsing any buffered motion rows.
    """
    joints: List[str] = []
    hierarchy = motion = False
    frames = None
    with Path(path).open("rb") as fh:
        for raw in fh:
            line = raw.decode("utf-8").strip()
            if line == "HIERARCHY":
                hierarchy = True
            elif line == "MOTION":
                motion = True
            elif hierarchy and not motion and re.match(r"^(ROOT|JOINT)\s+", line):
                joints.append(line.split()[1].rsplit(":", 1)[-1])
            elif motion and line.startswith("Frames:"):
                try:
                    frames = int(line.split(":", 1)[1])
                except ValueError as e:
                    raise FbxReadError("invalid BVH Frames") from e
            elif line.startswith("Frame Time:"):
                if not hierarchy or not motion or frames is None:
                    raise FbxReadError("incomplete BVH header")
                try:
                    frame_time = float(line.split(":", 1)[1])
                except ValueError as e:
                    raise FbxReadError("invalid BVH Frame Time") from e
                return {"joints": joints, "frames": frames, "frame_time": frame_time}
    raise FbxReadError("BVH requires HIERARCHY, MOTION, Frames and Frame Time")


def _node_header(fh, hdr: struct.Struct):
    """``(end_offset, num_props, prop_bytes, name)`` of the node at the cursor,
    or ``None`` at the null record that closes a nested list."""
    raw = fh.read(hdr.size)
    if len(raw) < hdr.size:
        return None
    end, nprops, propbytes = hdr.unpack(raw)
    if end == 0:
        return None
    name_len = fh.read(1)
    if not name_len:
        return None
    name = fh.read(name_len[0])
    return end, nprops, propbytes, name.decode("utf-8", "replace")


MAX_PROP_BLOB_BYTES = 16 * 1024 * 1024


def _check_node_bounds(pos: int, end: int, propbytes: int, limit: int) -> None:
    """Validate FBX node offsets so corrupt/malicious files cannot loop or OOM."""
    if end <= pos or end > limit or propbytes < 0 or pos + propbytes > end:
        raise FbxReadError("corrupt FBX node bounds")


def _read_prop_blob(fh, propbytes: int) -> bytes:
    if propbytes > MAX_PROP_BLOB_BYTES:
        raise FbxReadError(f"FBX property block exceeds {MAX_PROP_BLOB_BYTES} bytes")
    blob = fh.read(propbytes)
    if len(blob) != propbytes:
        raise FbxReadError("truncated FBX property block")
    return blob


def _scalar_props(blob: bytes) -> List[Any]:
    """The SCALAR properties of one property blob, in order.

    Only what a take needs is decoded: integers, doubles and strings. An array
    property (the encoded curve data) is skipped by its own length — this
    walker never inflates one, which is the whole point of it.
    """
    out: List[Any] = []
    i = 0
    n = len(blob)
    try:
        while i < n:
            code = blob[i:i + 1].decode("ascii", "replace")
            i += 1
            if code == "Y":
                if i + 2 > n: raise FbxReadError("truncated FBX int16")
                out.append(struct.unpack_from("<h", blob, i)[0]); i += 2
            elif code == "C":
                if i + 1 > n: raise FbxReadError("truncated FBX bool")
                out.append(bool(blob[i])); i += 1
            elif code == "I":
                if i + 4 > n: raise FbxReadError("truncated FBX int32")
                out.append(struct.unpack_from("<i", blob, i)[0]); i += 4
            elif code == "F":
                if i + 4 > n: raise FbxReadError("truncated FBX float32")
                out.append(struct.unpack_from("<f", blob, i)[0]); i += 4
            elif code == "D":
                if i + 8 > n: raise FbxReadError("truncated FBX float64")
                out.append(struct.unpack_from("<d", blob, i)[0]); i += 8
            elif code == "L":
                if i + 8 > n: raise FbxReadError("truncated FBX int64")
                out.append(struct.unpack_from("<q", blob, i)[0]); i += 8
            elif code in ("S", "R"):
                if i + 4 > n: raise FbxReadError("truncated FBX string length")
                ln = struct.unpack_from("<I", blob, i)[0]; i += 4
                if i + ln > n: raise FbxReadError("truncated FBX string body")
                raw = blob[i:i + ln]; i += ln
                out.append(raw.decode("utf-8", "replace") if code == "S" else b"")
            elif code in ("f", "d", "l", "i", "b"):
                if i + 12 > n: raise FbxReadError("truncated FBX array header")
                _len, _enc, comp = struct.unpack_from("<III", blob, i)
                if i + 12 + comp > n: raise FbxReadError("truncated FBX array body")
                i += 12 + comp
                out.append(None)
            else:
                raise FbxReadError(f"unknown property code {code!r}")
    except struct.error as exc:
        raise FbxReadError("malformed FBX property blob") from exc
    return out


def fbx_takes(path: Path) -> List[Dict[str, Any]]:
    """Every animation take of a binary FBX or the single take of a BVH — ``[{index, name, duration_s}]``,
    in FILE ORDER.

    The INDEX is the contract with the converter, not the name: Blender caps
    an ID name at 63 characters and prefixes it with the object and layer, so
    a long take name arrives there truncated and cannot be matched back. The
    order, on the other hand, survives — Blender creates one action per stack
    as it reads them, so the n-th take here is the n-th action there.

    This is a SEEK walker, not a parser: every node that cannot contain a take
    is skipped by its own end offset, and the encoded curve arrays — the bulk
    of such a file — are never read, let alone inflated. A 87 MB file with 121
    takes and 60 984 curves is answered in well under a second, and the peak
    memory is one property blob.
    """
    path = Path(path)
    if path.suffix.lower() == ".bvh":
        header = bvh_header(path)
        return [{"index": 0, "name": path.stem,
                 "duration_s": round(header["frames"] * header["frame_time"], 3)}]
    file_size = path.stat().st_size
    out: List[Dict[str, Any]] = []
    with path.open("rb") as fh:
        # "Kaydara FBX Binary  " + NUL, then two more bytes, then the version.
        if fh.read(20) != b"Kaydara FBX Binary  ":
            raise FbxReadError("not a binary FBX")
        fh.seek(23)
        ver_raw = fh.read(4)
        if len(ver_raw) < 4:
            raise FbxReadError("truncated FBX version header")
        version = struct.unpack("<I", ver_raw)[0]
        hdr = _HDR_WIDE if version >= 7500 else _HDR_NARROW
        while True:
            head = _node_header(fh, hdr)
            if head is None:
                break
            end, nprops, propbytes, name = head
            _check_node_bounds(fh.tell(), end, propbytes, file_size)
            if name != "Objects":
                fh.seek(end)
                continue
            # Inside Objects: read the stacks, skip everything else.
            fh.seek(fh.tell() + propbytes)
            while fh.tell() < end:
                child = _node_header(fh, hdr)
                if child is None:
                    break
                c_end, c_nprops, c_propbytes, c_name = child
                _check_node_bounds(fh.tell(), c_end, c_propbytes, end)
                if c_name != "AnimationStack":
                    fh.seek(c_end)
                    continue
                props = _scalar_props(_read_prop_blob(fh, c_propbytes)) if c_nprops else []
                take = ""
                for value in props:
                    if isinstance(value, str) and value:
                        take = value.split("\x00")[0]
                        break
                start = stop = 0
                while fh.tell() < c_end:
                    sub = _node_header(fh, hdr)
                    if sub is None:
                        break
                    s_end, s_nprops, s_propbytes, s_name = sub
                    _check_node_bounds(fh.tell(), s_end, s_propbytes, c_end)
                    if s_name != "Properties70":
                        fh.seek(s_end)
                        continue
                    fh.seek(fh.tell() + s_propbytes)
                    while fh.tell() < s_end:
                        pnode = _node_header(fh, hdr)
                        if pnode is None:
                            break
                        p_end, p_nprops, p_propbytes, _p_name = pnode
                        _check_node_bounds(fh.tell(), p_end, p_propbytes, s_end)
                        pv = _scalar_props(_read_prop_blob(fh, p_propbytes)) if p_nprops else []
                        if pv and pv[0] == "LocalStart":
                            start = next((v for v in pv[1:] if isinstance(v, int)), 0)
                        elif pv and pv[0] == "LocalStop":
                            stop = next((v for v in pv[1:] if isinstance(v, int)), 0)
                        fh.seek(p_end)
                    fh.seek(s_end)
                out.append({"index": len(out), "name": take,
                            "duration_s": round(max(0, stop - start)
                                                / _FBX_TICKS_PER_S, 4)})
                fh.seek(c_end)
            break  # Objects is the only block that carries takes
    return out


def _cached_takes(path: Path) -> List[Dict[str, Any]]:
    """:func:`fbx_takes`, cached on the same key as the probe."""
    try:
        st = path.stat()
    except OSError:
        return []
    key = str(path)
    hit = _takes_cache.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        takes = fbx_takes(path)
    except (FbxReadError, OSError, struct.error) as e:
        logger.debug("take listing failed for %s: %s", path.name, e)
        takes = []
    _takes_cache[key] = (st.st_mtime_ns, st.st_size, takes)
    return takes


def probe_fbx(path: Path) -> Dict[str, Any]:
    """What rig does this file carry — ``{skeleton_family, bone_count,
    has_fingers, is_rest_candidate, take_count}`` plus ``error`` when the file
    cannot be read at all.

    ``skeleton_family`` is ``""`` when no signature matches: an unknown rig,
    which the importer refuses (the retargeter has no bone map for it).

    BVH reads joint names and timing from its text header, without motion rows.
    FBX is walked in ``MAX_PROBE_BYTES`` chunks and the walk STOPS at the
    chunk that identifies the family — an animation export is answered by its
    first chunk, a skinned character export (mesh first, armature last) is
    followed to wherever its armature sits, and neither costs more memory than
    the other. ``bone_count`` therefore counts the mapped names seen UP TO that
    chunk; the names of one armature are written as one block, so in practice
    that is all of them.

    ``take_count`` comes from :func:`fbx_takes`, a separate seek walk that
    reads no curve data — a pack file with a hundred animations costs about as
    much here as a single-take export.
    """
    path = Path(path)
    out: Dict[str, Any] = {"skeleton_family": "", "bone_count": 0,
                           "has_fingers": False,
                           "is_rest_candidate": is_rest_name(path.name),
                           "take_count": 0}
    tokens: set = set()
    family = ""
    try:
        if path.suffix.lower() == ".bvh":
            tokens = set(bvh_header(path)["joints"])
            family = _match_family(tokens)
        else:
            with path.open("rb") as fh:
                carry = b""
                while True:
                    chunk = fh.read(MAX_PROBE_BYTES)
                    if not chunk:
                        break
                    # A node name can straddle the read boundary; the tail of the
                    # previous chunk is re-scanned with this one so the split
                    # cannot swallow one.
                    tokens |= _tokens(carry + chunk if carry else chunk)
                    family = _match_family(tokens)
                    if family:
                        break
                    carry = chunk[-_TOKEN_OVERLAP:]
    except (OSError, FbxReadError, UnicodeError) as e:
        out["error"] = str(e)
        return out
    if family:
        out["skeleton_family"] = family
        out["bone_count"] = sum(1 for n in BONE_NAMES.get(family, ()) if n in tokens)
        out["has_fingers"] = any(n in tokens for n in FINGER_NAMES.get(family, ()))
    # How many animations the file holds. One is the ordinary case and needs no
    # choice; more than one means the caller MUST name a take, and the listing
    # is what tells a user that before they try.
    try:
        out["take_count"] = len(fbx_takes(path))
    except (FbxReadError, OSError, struct.error) as e:
        logger.debug("take count failed for %s: %s", path.name, e)
    return out


def file_spec(entry: Any) -> Tuple[str, Optional[int]]:
    """One source address → ``(relative name, take index or None)``.

    THE address form of this module: ``{"name": "pack.fbx", "take": 7}``. A
    file that holds a single animation passes ``take`` as null (or leaves it
    out); a pack file names which of its stacks it means. There is deliberately
    no second, shorter spelling — a bare string would have to mean "take 0",
    and "the first one" is exactly the guess that hands a user the wrong
    animation under the right name.
    """
    if not isinstance(entry, dict):
        raise ClipImportError(
            "a source is {name, take}, not " + type(entry).__name__)
    name = safe_inbox_name(entry.get("name"))
    raw = entry.get("take")
    if raw is None or raw == "":
        return name, None
    try:
        take = int(raw)
    except (TypeError, ValueError):
        raise ClipImportError(f"{name}: take must be a number, got {raw!r}")
    if take < 0:
        raise ClipImportError(f"{name}: take must not be negative")
    return name, take


def resolve_take(name: str, take: Optional[int]) -> Dict[str, Any]:
    """Checks one address against the file and returns what Blender needs —
    ``{take, take_count, take_name}``.

    A file with several animations MUST name one: picking silently would mean
    picking the first, which is what the FBX importer assigns and what nobody
    asked for. A file with one animation may name it or not.
    """
    return _prepare_take(inbox_path(name), take, name=name)


def _prepare_take(path: Path, take: Optional[int], *, name: str,
                  allow_multiple: bool = False) -> Dict[str, Any]:
    """Resolve a take on an already validated inbox or staged path."""
    takes = _cached_takes(path)
    count = len(takes)
    if take is None:
        if count > 1 and not allow_multiple:
            raise ClipImportError(
                f"{name}: this file holds {count} animations — pick one")
        return {"take": None, "take_count": count, "take_name": ""}
    if not 0 <= take < max(count, 1):
        raise ClipImportError(f"{name}: no take {take} — the file has {count}")
    return {"take": take, "take_count": count,
            "take_name": takes[take]["name"] if takes else ""}


def inbox_takes(name: Any) -> List[Dict[str, Any]]:
    """Every take of ONE inbox file, addressed by its relative path.

    The list is what the import form offers as a choice; the ``index`` of the
    entry the user picks is what travels to the converter (see
    :func:`fbx_takes` on why the name cannot).
    """
    rel = safe_inbox_name(name)
    takes = _cached_takes(get_clips_inbox_dir() / rel)
    names = [t["name"] for t in takes]
    # ``pair`` is the partner's INDEX, so the picker can preselect the other
    # half the way it preselects a partner FILE for a single-take export;
    # ``group`` the indices of a scene of three or more, in role order.
    return [dict(t, pair=partner_take(t["name"], names),
                 group=group_takes(t["name"], names)) for t in takes]


def _cached_probe(path: Path) -> Dict[str, Any]:
    try:
        st = path.stat()
    except OSError as e:
        return {"skeleton_family": "", "bone_count": 0, "has_fingers": False,
                "is_rest_candidate": is_rest_name(path.name), "take_count": 0,
                "error": str(e)}
    key = str(path)
    hit = _probe_cache.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    probe = probe_fbx(path)
    _probe_cache[key] = (st.st_mtime_ns, st.st_size, probe)
    return probe


def safe_inbox_name(raw: Any) -> str:
    """A file INSIDE the inbox as a relative POSIX path (``walk.fbx`` or
    ``pack/female/walk.fbx``) — no traversal, no absolute path, no hidden
    segment, only a clip extension. Raises ``ClipImportError`` on anything
    else and returns the normalised form (forward slashes, no empty segments).

    This is the ONE gate between a request and the file system here: the whole
    API talks in these relative paths and nothing else. Beyond the segment
    rules, the resolved path has to lie under the resolved inbox root — a
    symlink pointing out of the inbox is refused the same way ``..`` is.
    """
    name = str(raw or "").strip()
    if not name:
        raise ClipImportError("file name must not be empty")
    if "\\" in name or name.startswith("/"):
        raise ClipImportError(f"not a path inside the inbox: {name!r}")
    segments = [seg for seg in name.split("/") if seg]
    if not segments:
        raise ClipImportError(f"not a path inside the inbox: {name!r}")
    for seg in segments:
        # "." and ".." fall under "starts with a dot" — hidden segments (and
        # the `.preview` scratch folder) are never addressable.
        if seg.startswith(".") or Path(seg).name != seg:
            raise ClipImportError(f"not a path inside the inbox: {name!r}")
    if Path(segments[-1]).suffix.lower() not in INBOX_EXTS:
        raise ClipImportError(f"only {', '.join(INBOX_EXTS)} files can be imported")
    rel = "/".join(segments)
    root = get_clips_inbox_dir().resolve()
    resolved = (root / rel).resolve()
    if root not in resolved.parents:
        raise ClipImportError(f"not a path inside the inbox: {name!r}")
    return rel


def inbox_path(name: str) -> Path:
    """The file behind a validated inbox path — existence is NOT checked."""
    return get_clips_inbox_dir() / safe_inbox_name(name)


def inbox_rel(path: Path) -> str:
    """The relative POSIX path the API speaks for an inbox file."""
    return path.relative_to(get_clips_inbox_dir()).as_posix()


def _walk_inbox(directory: Path, root: Path) -> List[Path]:
    """Importable files under ``directory``, recursively; hidden files and
    hidden folders (``.preview`` among them) are skipped, and so is anything
    that resolves outside ``root`` (the resolved inbox) — a symlink pointing
    out would be listed but refused by the gate, a useless entry. Within one
    folder the files come first, then the subfolders — each sorted by name."""
    files: List[Path] = []
    subdirs: List[Path] = []
    try:
        children = list(directory.iterdir())
    except OSError:
        return []
    for child in children:
        if child.name.startswith("."):
            continue
        try:
            if root not in child.resolve().parents:
                continue
        except OSError:
            continue
        if child.is_dir():
            subdirs.append(child)
        elif child.is_file() and child.suffix.lower() in INBOX_EXTS:
            files.append(child)
    files.sort(key=lambda p: p.name.lower())
    subdirs.sort(key=lambda p: p.name.lower())
    for sub in subdirs:
        files.extend(_walk_inbox(sub, root))
    return files


def inbox_files() -> List[Path]:
    """Every importable file lying in the inbox or one of its subfolders:
    the root's files first, then folder by folder. A missing directory is the
    normal empty state."""
    root = get_clips_inbox_dir()
    if not root.is_dir():
        return []
    return _walk_inbox(root, root.resolve())


def inbox_entries() -> List[Dict[str, Any]]:
    """The inbox as the admin sees it: ``{name, size, mtime, probe}`` per
    file, ``name`` being the relative path (``pack/walk.fbx``)."""
    out = []
    for p in inbox_files():
        st = p.stat()
        out.append({"name": inbox_rel(p), "size": st.st_size,
                    "mtime": st.st_mtime, "probe": _cached_probe(p)})
    return out


#: Name patterns of a recorded PAIR: one prefix pair and three suffix pairs.
#: Longest suffix first — ``__a`` must win over ``_a``.
PAIR_PREFIXES = (("female_", "male_"),)
PAIR_SUFFIXES = (("__a", "__b"), ("_a", "_b"), ("_l", "_r"))


def partner_names(name: str) -> List[str]:
    """Every file name that WOULD be the partner half of ``name`` — lowercase
    candidates, whether or not such a file exists."""
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    low = stem.lower()
    out: List[str] = []
    for a, b in PAIR_PREFIXES:
        for first, second in ((a, b), (b, a)):
            if low.startswith(first):
                out.append(second + low[len(first):] + ext)
    for a, b in PAIR_SUFFIXES:
        match = next(((f, s) for f, s in ((a, b), (b, a)) if low.endswith(f)), None)
        if match:
            first, second = match
            out.append(low[: -len(first)] + second + ext)
            break            # the LONGEST matching suffix decides ("__a", not "_a")
    return out


#: A take name in a pack names its ROLE before the scene it belongs to:
#: "Female[A]_Resting_Loop0" — a word for the kind of performer, an optional
#: slot letter when a scene has several of that kind, then the scene and phase.
_TAKE_ROLE_RE = re.compile(
    r"^(?P<who>[A-Za-z]+)(?P<slot>\[[A-Za-z0-9]+\])?[_-](?P<rest>.+)$")

#: The counterpart words, from the same table the file-name rule uses.
PAIR_ROLE_WORDS = tuple((a.strip("_-"), b.strip("_-")) for a, b in PAIR_PREFIXES)


def _take_role(name: str) -> Optional[Tuple[str, str, str]]:
    """``(role word, slot, scene)`` of a take name, all lowercase — or None
    when the name carries no role marker at all."""
    m = _TAKE_ROLE_RE.match(name.strip())
    if not m:
        return None
    return (m.group("who").lower(), (m.group("slot") or "").lower(),
            m.group("rest").lower())


def partner_take(name: str, names: List[str]) -> Optional[int]:
    """Index in ``names`` of the take that plays the OTHER half of the same
    scene as ``name`` — the take-level twin of :func:`pair_suggestion`.

    Both halves of a scene live in ONE pack file, so the partner is not
    another file but another take: the same scene and the same phase, played
    by the counterpart role. Preference is the counterpart word at the SAME
    slot first (a scene with three performers of one kind still pairs A with
    A), then the counterpart word at any slot.

    Returns None when nothing matches — a suggestion pointing at the wrong
    animation is worse than no suggestion, exactly as in
    :func:`pair_suggestion`.
    """
    me = _take_role(name)
    if me is None:
        return None
    mates = {b for a, b in PAIR_ROLE_WORDS if a == me[0]}
    mates |= {a for a, b in PAIR_ROLE_WORDS if b == me[0]}
    best: Optional[Tuple[int, int]] = None
    for i, other in enumerate(names):
        if other == name:
            continue
        o = _take_role(other)
        # Same scene AND same phase: the partner of a cycle is the partner's
        # cycle, never their climax.
        if o is None or o[2] != me[2]:
            continue
        if o[0] == me[0] and o[1] == me[1]:
            continue
        if o[0] in mates:
            score = 0 if o[1] == me[1] else 1
        else:
            continue
        if best is None or score < best[0]:
            best = (score, i)
    return None if best is None else best[1]


def _role_order(role: Tuple[str, str, str]) -> Tuple[int, str]:
    """Sort key of a take role: the role WORDS in the order of
    ``PAIR_ROLE_WORDS`` (female before male, so a pair's A half is the
    woman as in every pair imported so far), then the slot letter."""
    words = [w for pair in PAIR_ROLE_WORDS for w in pair]
    return (words.index(role[0]) if role[0] in words else len(words), role[1])


def group_takes(name: str, names: List[str]) -> Optional[List[int]]:
    """Indices in ``names`` of every take of the SAME scene and phase as
    ``name`` when three or more performers play it ("Female[A]_X_Loop0",
    "Female[B]_X_Loop0", "Male[A]_X_Loop0"), in ROLE order — the first is
    role A (see :func:`_role_order`). None for a pair, a solo take, a take
    without a role marker or more performers than ``CLIP_ROLES`` has
    letters: the pair keeps :func:`partner_take`."""
    me = _take_role(name)
    if me is None:
        return None
    members = []
    for i, other in enumerate(names):
        o = _take_role(other)
        if o is not None and o[2] == me[2]:
            members.append((_role_order(o), i))
    if not 3 <= len(members) <= len(CLIP_ROLES):
        return None
    return [i for _key, i in sorted(members)]


#: A take word's gender, for the role assignment an import writes.
_WORD_GENDER = {"female": "female", "male": "male"}


def role_gender_from_names(names: List[str]) -> Dict[str, str]:
    """``{role: gender}`` read off the take (or file) names of a pair or
    group in role order — every name has to say "Female…" or "Male…", and
    not all the same; otherwise ``{}`` (the admin assigns it in the Poses
    tab)."""
    if len(names) < 2:
        return {}
    out = {}
    for role, name in zip(CLIP_ROLES, names):
        who = _take_role(Path(name).stem)
        gender = _WORD_GENDER.get(who[0]) if who else None
        if gender is None:
            return {}
        out[role] = gender
    return clip_role_gender({"roles": list(out), "role_gender": out})


def pair_suggestion(name: str) -> str:
    """The partner file of ``name`` (a relative inbox path) — but only when it
    really lies in the SAME folder of the inbox. ``""`` when nothing matches;
    a suggestion that names a missing file would be a broken import waiting to
    happen."""
    have = {inbox_rel(p).lower(): inbox_rel(p) for p in inbox_files()}
    folder, _, base = name.rpartition("/")
    prefix = folder.lower() + "/" if folder else ""
    for candidate in partner_names(base):
        hit = have.get(prefix + candidate)
        if hit and hit.lower() != name.lower():
            return hit
    return ""


def rest_suggestion() -> str:
    """The first file in the inbox (root first, then the subfolders) that
    looks like a reference pose, as a relative path; ``""`` when there is
    none."""
    for p in inbox_files():
        if is_rest_name(p.name):
            return inbox_rel(p)
    return ""


def delete_inbox(name: str) -> bool:
    """Removes one inbox file. False when it was not there — deleting twice is
    not an error, the file is gone either way. An emptied subfolder is left
    in place: the user made it, the user removes it."""
    path = inbox_path(name)
    _probe_cache.pop(str(path), None)
    _takes_cache.pop(str(path), None)
    if not path.is_file():
        return False
    path.unlink()
    return True


def preview_dir() -> Path:
    """Where probe conversions land (inside the inbox, hidden): one run
    directory per probe, ``.preview/<token>/``."""
    return get_clips_inbox_dir() / ".preview"


#: How long a probe's files stay fetchable: a later probe removes run
#: directories older than this, never a younger one — two tabs (or a double
#: click) probing at once must not delete each other's files.
PREVIEW_KEEP_S = 3600

#: ``<token>-preview.fbx`` / ``<token>-preview__<role>.fbx`` — the ONE path
#: segment a probe URL carries; the token names the run directory.
_PREVIEW_NAME_RE = re.compile(r"^([0-9a-f]{12})-(preview(?:__[a-e])?\.fbx)$")


def _new_preview_run() -> Tuple[str, Path]:
    """A fresh run directory for one probe, after sweeping old ones."""
    root = preview_dir()
    root.mkdir(parents=True, exist_ok=True)
    horizon = time.time() - PREVIEW_KEEP_S
    for old in root.iterdir():
        try:
            if old.is_dir() and old.stat().st_mtime < horizon:
                shutil.rmtree(old, ignore_errors=True)
            elif old.is_file() and old.name.startswith("preview"):
                old.unlink(missing_ok=True)     # the single-folder layout before runs
        except OSError:
            continue
    while True:
        token = uuid.uuid4().hex[:12]
        run = root / token
        try:
            run.mkdir()
            return token, run
        except FileExistsError:
            continue


def preview_clip_path(name: str) -> Optional[Path]:
    """A probe clip by its URL name — only the names a probe hands out."""
    m = _PREVIEW_NAME_RE.match(str(name or ""))
    if not m:
        return None
    if m.group(2) != "preview.fbx" and m.group(2) not in {f"preview__{r}.fbx" for r in CLIP_ROLES}:
        return None
    p = preview_dir() / m.group(1) / m.group(2)
    return p if p.is_file() else None


def target_dir(target: str) -> Path:
    """The clip library an import writes into."""
    return get_animation_clips_dir() if target == "free" else get_licensed_clips_dir()


def import_fbx(kind: str, files: List[Any], *, rest_file: Optional[Any] = None,
               clip_set: str = "", start_s: float = 0.0,
               end_s: Optional[float] = None, loop_s: Optional[float] = None,
               root_motion: str = "strip", overwrite: bool = False,
               offsets_m: Optional[Dict[str, List[float]]] = None,
               loops: Optional[bool] = None, speed: float = 1.0,
               yaw_deg: float = 0.0, level_head: bool = False,
               target: str = "licensed", redistributable: bool = False,
               out_dir: Optional[Path] = None, rig: Optional[Path] = None,
               fps: int = 30, timeout_s: int = 900,
               preview: bool = False) -> Dict[str, Any]:
    """Retargets one inbox file (or a pair, or a group) onto the library rig
    and writes the clip into the chosen library.

    ``files`` is one relative inbox path, or two to five — role A first, then
    B, C … (see :func:`safe_inbox_name` for the form; a pack file names a
    take per role); ``offsets_m`` is ``{role: [side, up, forward]}`` metres
    for packs whose roles were not recorded in one space; ``rest_file`` is an
    optional reference-pose export of the SAME rig, which gives the bones their
    real twist instead of a positional reconstruction. ``root_motion``
    (``animation_clips.ROOT_MOTION_MODES``) is meaningless for a pair or group
    (the roots carry the contact geometry) — the converter gets ``strip``
    there, exactly as in the CMU import. A pair or group whose take (or file)
    names say "Female…"/"Male…" gets its ``role_gender`` written at once.

    Everything refusable raises ``ClipImportError``; "the kind is already
    there" raises ``ClipKindExists`` so a route can answer 409.

    ``yaw_deg`` is the orientation dial shared with the CMU import
    (``cmu_clip._frame_takes``): the clip is turned about the vertical by that
    many degrees after the frame of reference is built.

    ``level_head`` puts the head upright on the neck (``_cmu.level_head``):
    the median sagittal head pitch of the kept frames is taken out of every
    frame. Generated animations get this wrong wholesale — a Meshy AI biped
    measured −107.7 deg where the library's own standing clips sit at −4.4 —
    and the retarget passes it on faithfully, because a hanging head is what
    the source says.

    ``preview`` runs the very same conversion into the inbox's ``.preview``
    folder (kind ``preview``), touches no library and no cache, and returns
    the URLs a viewer plays — so the offset, window and reference pose can be
    judged BEFORE anything is imported.
    """
    kind = cmu_import.validate_kind(kind)
    target = str(target or "licensed").strip().lower()
    if target not in ("free", "licensed"):
        raise ClipImportError("target must be 'free' or 'licensed'")
    if target == "free" and not redistributable:
        raise ClipImportError(
            "the free library is redistributable — tick 'redistributable' to "
            "confirm the licence allows it, or import into the licensed library")

    specs = [file_spec(f) for f in (files or [])]
    names = [n for n, _t in specs]
    if not 1 <= len(specs) <= len(CLIP_ROLES):
        raise ClipImportError(
            f"an import takes one source, or 2..{len(CLIP_ROLES)} for a pair or group")
    root_motion = cmu_import.validate_root_motion(
        root_motion, loop_s if len(specs) == 1 else None)
    seen_specs = [(n.lower(), t) for n, t in specs]
    if len(set(seen_specs)) != len(seen_specs):
        raise ClipImportError(
            "every role needs its own source — one take cannot play two roles")
    paths_in: List[Path] = []
    take_specs: List[Dict[str, Any]] = []
    src_family = ""
    for name, take in specs:
        p = inbox_path(name)
        if not p.is_file():
            raise ClipImportError(f"no such file in the inbox: {name}")
        family, take_spec = _prepare_source(p, take, name=name,
                                           src_family=src_family)
        src_family = src_family or family
        take_specs.append(take_spec)
        paths_in.append(p)

    rest_path: Optional[Path] = None
    rest_spec: Dict[str, Any] = {}
    if rest_file:
        rest_name, rest_take = file_spec(rest_file)
        rest_path = inbox_path(rest_name)
        if not rest_path.is_file():
            raise ClipImportError(f"no such reference pose in the inbox: {rest_name}")
        rest_spec = _prepare_rest(rest_path, rest_take, src_family,
                                  name=rest_name)

    cset = str(clip_set or "").strip().lower()
    if cset and ("/" in cset or "\\" in cset or cset in (".", "..")):
        raise ClipImportError("set must be a plain directory name")
    if not preview and not overwrite and kind in existing_kinds(cset, target):
        raise ClipKindExists(
            f"'{kind}' already exists in the {target} library"
            f"{f' (set {cset})' if cset else ''} — tick overwrite to replace it")

    inputs, params = _prepare_job(
        kind, paths_in, take_specs, names, rest_path, rest_spec, rig=rig,
        fps=fps, start_s=start_s, end_s=end_s, root_motion=root_motion,
        loop_s=loop_s, loops=loops, offsets_m=offsets_m, speed=speed,
        yaw_deg=yaw_deg, level_head=level_head)
    if preview:
        params["kind"] = "preview"
        token, out = _new_preview_run()
        res = runner.run("fbx_clip", inputs=inputs, params=params, out_dir=out,
                         timeout_s=timeout_s)
        if not res["ok"]:
            shutil.rmtree(out, ignore_errors=True)
            raise ClipImportError(str(res.get("error") or "blender run failed"))
        base = f"/assets/clips-inbox/preview-clip/{token}-"
        urls = ({r: base + f"preview__{r}.fbx" for r in params["roles"]}
                if len(paths_in) >= 2 else {"solo": base + "preview.fbx"})
        return {"preview": True, "pair": len(paths_in) >= 2,
                "roles": params["roles"], "urls": urls,
                "sidecar": res.get("data") or {}, "seconds": res.get("seconds") or 0.0}

    out = Path(out_dir) if out_dir else target_dir(target)
    if cset:
        out = out / cset
    with library_write_lock(out):
        # Recheck after waiting for other library writers before conversion.
        if not overwrite and kind in existing_kinds(cset, target):
            raise ClipKindExists(f"'{kind}' already exists in the {target} library")
        out.mkdir(parents=True, exist_ok=True)
        res = _run_source(inputs, params, out, timeout_s)
        # An overwrite replaces the whole clip of the kind, not just the
        # files of the new shape: the old shape's halves, alts and own
        # sidecars go too (``remove_stale_kind_files``).
        stale = remove_stale_kind_files(
            out, kind, [Path(p) for p in (res.get("outputs") or {}).values()])
        if stale:
            logger.info("fbx clip import replaced: %s removed from %s%s", ", ".join(stale),
                        f"{cset}/" if cset else "", kind)

        # The clip entry cache, the pose dropdown and the animation-set fallback
        # all have to see a fresh kind at once, not after a restart — the ONE
        # reload every clip-library change goes through.
        reload_clip_caches()

        entry = next((e for e in clip_entries()
                      if e["kind"] == kind and e["set"] == cset and e["source"] == target),
                     None)
        logger.info("fbx clip imported: %s -> %s%s (%s, %.1fs)", ", ".join(names),
                    f"{cset}/" if cset else "", kind, target, res.get("seconds") or 0.0)
        return {
            "kind": kind,
            "set": cset,
            "target": target,
            "pair": len(paths_in) >= 2,
            "roles": params["roles"],
            "files": names,
            "rest_file": inbox_rel(rest_path) if rest_path is not None else "",
            "sidecar": res.get("data") or {},
            "outputs": [Path(p).name for p in (res.get("outputs") or {}).values()],
            "seconds": res.get("seconds") or 0.0,
            "clip": None if entry is None else {
                "kind": entry["kind"], "role": entry["role"], "set": entry["set"],
                "source": entry["source"], "filename": entry["path"].name,
                "url": "/assets/animation-clips/"
                       + ("licensed/" if entry["source"] == "licensed" else "")
                       + entry["rel"],
            },
        }


#: Whole take names (letters only, lowercase) that mean "reference pose".
_REST_TAKE_NAMES = frozenset({"tpose", "apose", "rest", "restpose", "bind", "bindpose"})

#: How far a recomputed role point may lie from the scene's stored one before
#: an alt import refuses: the frame the alt is put into has to be the scene's.
ALT_FRAME_TOLERANCE_M = 0.005


def _scene_source(name: str) -> Path:
    """An inbox file a scene's sidecar names. The inbox may have been sorted
    into folders since (``Pack/x.fbx`` → ``Adult/Pack/x.fbx``): then the ONE
    inbox file with that name, never a guess between several."""
    p = inbox_path(name)
    if p.is_file():
        return p
    base = Path(name).name.lower()
    hits = [f for f in inbox_files() if f.name.lower() == base]
    if len(hits) != 1:
        raise ClipImportError(
            f"the scene's source {name} is "
            + ("not in the inbox any more" if not hits else "in the inbox more than once"))
    return hits[0]


def rebuild_record(meta: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """The ``source.rebuild`` block of a scene's sidecar (``fbx_clip``; review
    04#4): ``window_s`` [start, end|None] in source seconds, the import dial
    ``yaw_deg``, ``level_head`` and the ordered ``orient_bakes``. A sidecar
    written before the block existed does not say over which window its
    halves were converted nor which turns and lifts were baked into them since
    — an alt half built from it would cover another span or stand in another
    frame. That is refused, never guessed."""
    source = meta.get("source")
    rebuild = source.get("rebuild") if isinstance(source, dict) else None
    window = rebuild.get("window_s") if isinstance(rebuild, dict) else None
    if not (isinstance(rebuild, dict) and isinstance(window, list) and len(window) == 2
            and isinstance(rebuild.get("orient_bakes"), list)
            and "yaw_deg" in rebuild and "level_head" in rebuild):
        raise ClipImportError(
            f"'{kind}' cannot take an alt half: its sidecar does not record the import "
            "window and the orientation bakes of its halves (it was imported before "
            "they were recorded), so a rebuilt half could cover a different span or "
            "miss a later turn or lift — re-import the clip with overwrite, then "
            "import the alt again")
    for bake in rebuild["orient_bakes"]:
        if not isinstance(bake, dict):
            raise ClipImportError(f"'{kind}': an orientation bake in its sidecar is not an object")
    return rebuild


def _frame_inputs(meta: Dict[str, Any]) -> Dict[str, Any]:
    """What an alt run is built from, minus what may change between the read
    before the library lock and the one under it (the orientation bakes, the
    other alts): a difference means the scene was re-imported meanwhile."""
    source = dict(meta.get("source") or {})
    source.pop("alt_takes", None)
    rebuild = source.get("rebuild")
    if isinstance(rebuild, dict):
        source["rebuild"] = {k: v for k, v in rebuild.items() if k != "orient_bakes"}
    geometry = meta.get("geometry") or {}
    return {"source": source, "roles": meta.get("roles"), "fps": meta.get("fps"),
            "speed": meta.get("speed"), "frames": meta.get("frames"),
            "anchor_s": geometry.get("anchor_s"), "anchor_frame": geometry.get("anchor_frame")}


def replay_orient_bakes(files: Dict[str, Path], bakes: List[Dict[str, Any]], *,
                        rig: Path, fps: int, anchor_frame: int, work: Path,
                        timeout_s: int = 900) -> Tuple[Dict[str, Path], Dict[str, Dict[str, Any]]]:
    """Runs the recorded orientation bakes again, in order, over freshly
    converted files — one ``clip_orient`` run per bake with exactly the
    numbers ``orient_clip`` gave it, so the files take the same turns, lifts
    and shifts (and FBX round trips) the library's halves took.

    ``files`` is ``{role key: path}`` with role keys as in the sidecar
    (``"a"``, ``"b"``, ``"b~wave"``); a bake's ``role_shift_cm`` moves every
    file of that base role, an alt half with its role — as ``orient_clip``
    does. Returns the final paths and, per role key, the root measured on
    the last written file the way ``orient_clip`` re-measures it
    (``start_xz_m`` at the first frame, ``anchor_xz_m`` at ``anchor_frame``).
    With no bake the files come back unchanged and nothing is measured."""
    from app.core.animation_clips import _xz_m
    current = dict(files)
    measured: Dict[str, Dict[str, Any]] = {}
    for i, bake in enumerate(bakes):
        slots = {f"src_{n}": key for n, key in enumerate(current)}
        shifts = bake.get("role_shift_cm") or {}
        params = {k: float(bake.get(k) or 0.0)
                  for k in ("yaw_deg", "tilt_deg", "roll_deg", "height_cm")}
        params.update({
            "fps": int(fps), "anchor_frame": int(anchor_frame),
            "slot_shift_cm": {slot: [float(v) for v in shifts[key.split(ALT_SEPARATOR)[0]]]
                              for slot, key in slots.items()
                              if key.split(ALT_SEPARATOR)[0] in shifts}})
        out = Path(work) / f"replay-{i}"
        out.mkdir(parents=True, exist_ok=True)
        inputs: Dict[str, Path] = {"rig": Path(rig)}
        inputs.update({slot: current[key] for slot, key in slots.items()})
        res = runner.run("clip_orient", inputs=inputs, params=params, out_dir=out,
                         timeout_s=timeout_s)
        if not res["ok"]:
            raise ClipImportError(f"replaying orientation bake {i + 1} of {len(bakes)} "
                                  f"failed: {res.get('error') or 'blender run failed'}")
        written = res.get("outputs") or {}
        clips = (res.get("data") or {}).get("clips") or {}
        for slot, key in slots.items():
            path = Path(written.get(slot) or "")
            if not path.is_file():
                raise ClipImportError(f"replaying orientation bake {i + 1}: "
                                      f"the Blender run wrote no file for {key}")
            current[key] = path
            d = clips.get(slot) or {}
            measured[key] = {"start_xz_m": _xz_m(d.get("root_after")),
                             "anchor_xz_m": _xz_m(d.get("root_after_anchor"))}
    return current, measured


def import_alt(kind: str, role: str, alt: str, file: Any, *, clip_set: str = "",
               target: str = "licensed", timeout_s: int = 900) -> Dict[str, Any]:
    """Import an ALT half of a pair or group clip already in the library
    (plan-gruppen-animationen.md, G6): ``file`` (``{name, take}``) plays
    ``role`` of ``kind`` differently — a replacement recorded with the same
    scene, e.g. a waiting role in another motion.

    The scene is converted AGAIN from the sources its sidecar names (files,
    takes, reference pose, per-role offsets, anchor time, dial), because its
    frame of reference — anchor frame, turn, origin, floor, contact shift —
    is defined by its own takes and stored nowhere as a transform. The alt
    take rides along in that frame and is the only file written:
    ``<kind>__<role>~<alt>.fbx``. The scene's halves stay untouched; that the
    frame was met is CHECKED, every recomputed role point has to lie within
    ``ALT_FRAME_TOLERANCE_M`` of the stored one, otherwise nothing is written.
    The sidecar gains ``alts.<role>`` (the names) and ``geometry.alts``
    (the alt's root at start and anchor frame).

    The alt FOLLOWS the scene's halves (review 04#4): it is converted over
    the import window the sidecar records (``source.rebuild``), and the
    orientation bakes applied to the halves since the import are replayed on
    it in order (:func:`replay_orient_bakes`). With bakes recorded, the
    scene's halves are rebuilt as files too, take the same replay, and the
    frame check measures THEM the way ``orient_clip`` measured the library's.
    The rebuilt frame count has to equal the scene's. A sidecar without the
    ``rebuild`` block is refused (:func:`rebuild_record`)."""
    kind = cmu_import.validate_kind(kind)
    role = str(role or "").strip().lower()
    alt = str(alt or "").strip().lower()
    if not ALT_NAME_RE.match(alt):
        raise ClipImportError("an alt name is lowercase letters, digits and '-'")
    target = str(target or "licensed").strip().lower()
    if target not in ("free", "licensed"):
        raise ClipImportError("target must be 'free' or 'licensed'")
    cset = str(clip_set or "").strip().lower()
    if cset and ("/" in cset or "\\" in cset or cset in (".", "..")):
        raise ClipImportError("set must be a plain directory name")
    out = target_dir(target) / cset if cset else target_dir(target)
    sidecar = out / f"{kind}.json"
    try:
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ClipImportError(f"'{kind}' has no readable sidecar in the {target} library: {e}")
    roles = list(meta.get("roles") or (["a", "b"] if meta.get("pair") else []))
    if len(roles) < 2:
        raise ClipImportError(f"'{kind}' is a solo clip — an alt replaces a role of a pair or group")
    if role not in roles:
        raise ClipImportError(f"'{kind}' has the roles {', '.join(roles)}, not '{role}'")
    if not (out / f"{kind}{ROLE_SEPARATOR}{role}.fbx").is_file():
        raise ClipImportError(f"'{kind}' has no file for role {role}")
    source = meta.get("source") or {}
    geometry = meta.get("geometry") or {}
    files, takes = list(source.get("files") or []), list(source.get("takes") or [])
    if source.get("format") != "fbx" or len(files) != len(roles) or len(takes) != len(roles):
        raise ClipImportError(f"'{kind}' was not imported from FBX takes per role — "
                              "its frame cannot be rebuilt")
    rebuild = rebuild_record(meta, kind)
    frame_inputs = _frame_inputs(meta)
    window = rebuild["window_s"]

    paths_in: List[Path] = []
    take_specs: List[Dict[str, Any]] = []
    family = ""
    for name, take in zip(files, takes):
        path = _scene_source(name)
        fam, spec = _prepare_source(path, take, name=name, src_family=family)
        family = family or fam
        paths_in.append(path)
        take_specs.append(spec)
    alt_name, alt_take = file_spec(file)
    alt_path = inbox_path(alt_name)
    if not alt_path.is_file():
        raise ClipImportError(f"no such file in the inbox: {alt_name}")
    _fam, alt_spec = _prepare_source(alt_path, alt_take, name=alt_name, src_family=family)

    rest_path: Optional[Path] = None
    rest_spec: Dict[str, Any] = {}
    if source.get("rest_file"):
        rest_name = str(source["rest_file"])
        rest_path = next((p for p in paths_in if p.name == Path(rest_name).name), None) \
            or _scene_source(rest_name)
        rest_take = source.get("rest_take")
        if rest_take is None:
            # Sidecars before 2026-11-03 name the file only: the take whose
            # WHOLE name is a reference pose ("Tpose" — not "…_Pose0", a
            # held frame of a scene) — exactly one, or the import stops.
            hits = [t["index"] for t in _cached_takes(rest_path)
                    if re.sub(r"[^a-z]", "", t["name"].lower()) in _REST_TAKE_NAMES]
            if len(hits) != 1:
                raise ClipImportError(
                    f"{rest_path.name}: the scene's reference take is not recorded and "
                    f"{len(hits)} takes look like one")
            rest_take = hits[0]
        rest_spec = _prepare_rest(rest_path, int(rest_take), family, name=rest_path.name)
    offsets = dict(source.get("offsets_m") or {})
    if source.get("offset_b_m"):
        offsets["b"] = list(source["offset_b_m"])
    # The import's own dial and window, not ``geometry.yaw_deg`` (that also
    # sums every later orient, which the bakes replay below).
    inputs, params = _prepare_job(
        kind, paths_in, take_specs, [str(f) for f in files], rest_path, rest_spec,
        fps=int(meta.get("fps") or 30), loops=bool(meta.get("loop")),
        start_s=float(window[0] or 0.0),
        end_s=None if window[1] is None else float(window[1]),
        offsets_m=offsets, speed=float(meta.get("speed") or 1.0),
        yaw_deg=float(rebuild["yaw_deg"] or 0.0),
        level_head=bool(rebuild["level_head"]))
    params["anchor_s"] = geometry.get("anchor_s")
    slot = next((k for k, v in inputs.items() if k != "rig" and v == alt_path), "")
    if not slot:
        slot = "alt_0"
        inputs[slot] = alt_path
    params["takes"] = list(params["takes"]) + [alt_spec]
    params["alts"] = [{"role": role, "name": alt}]
    params["alt_sources"] = [slot]
    params["export"] = "alts"
    stem = f"{kind}{ROLE_SEPARATOR}{role}{ALT_SEPARATOR}{alt}"

    import shutil
    from app.core.http_files import atomic_replace, sibling_stage
    alt_key = f"{role}{ALT_SEPARATOR}{alt}"
    with library_write_lock(out):
        # The sidecar read above may be stale by now (a loop/role-gender edit,
        # an orient): re-read it under the lock — nothing writes it while the
        # lock is held — take the bakes from it, check the frame against ITS
        # geometry and add only the alt's own keys to it.
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ClipImportError(
                f"'{kind}' has no readable sidecar in the {target} library any more: {e}")
        if not isinstance(meta, dict):
            raise ClipImportError(f"{sidecar.name} is not an object")
        bakes = list(rebuild_record(meta, kind)["orient_bakes"])
        if _frame_inputs(meta) != frame_inputs:
            raise ClipImportError(
                f"'{kind}' was re-imported while the alt import waited — nothing was "
                "written; run the alt import again")
        geometry = meta.get("geometry") or {}
        if bakes:
            params["export_roles"] = True
        with tempfile.TemporaryDirectory(prefix=".clip-alt-", dir=out) as temporary:
            res = runner.run("fbx_clip", inputs=inputs, params=params,
                             out_dir=Path(temporary), timeout_s=timeout_s)
            if not res["ok"]:
                raise ClipImportError(str(res.get("error") or "blender run failed"))
            data = res.get("data") or {}
            outputs = res.get("outputs") or {}
            produced = Path(outputs.get(stem) or "")
            if not produced.is_file():
                raise ClipImportError(f"the Blender run wrote no {stem}.fbx")
            if data.get("frames") != meta.get("frames"):
                raise ClipImportError(
                    f"the frame of '{kind}' could not be rebuilt from its sources "
                    f"({data.get('frames')} frames instead of {meta.get('frames')}) "
                    "— nothing was written")
            if bakes:
                halves: Dict[str, Path] = {}
                for r in roles:
                    half = Path(outputs.get(f"{kind}{ROLE_SEPARATOR}{r}") or "")
                    if not half.is_file():
                        raise ClipImportError(
                            f"the Blender run wrote no rebuilt {kind}{ROLE_SEPARATOR}{r}.fbx")
                    halves[r] = half
                halves[alt_key] = produced
                final, measured = replay_orient_bakes(
                    halves, bakes, rig=inputs["rig"], fps=int(meta.get("fps") or 30),
                    anchor_frame=int(geometry.get("anchor_frame") or 0),
                    work=Path(temporary), timeout_s=timeout_s)
                produced = final[alt_key]
                got = {r: measured[r] for r in roles}
                alt_geo = measured.get(alt_key)
            else:
                got = (data.get("geometry") or {}).get("roles") or {}
                alt_geo = ((data.get("geometry") or {}).get("alts") or {}).get(alt_key)
            want = geometry.get("roles") or {}
            drift = {r: math.dist(got[r]["anchor_xz_m"], want[r]["anchor_xz_m"])
                     for r in roles if r in got and r in want}
            if len(drift) != len(roles) or max(drift.values()) > ALT_FRAME_TOLERANCE_M:
                raise ClipImportError(
                    f"the frame of '{kind}' could not be rebuilt from its sources "
                    f"(role points off by {', '.join(f'{r} {d:.3f} m' for r, d in drift.items())}) "
                    "— nothing was written")
            dest = out / f"{stem}.fbx"
            with sibling_stage(dest) as stage:
                shutil.copy2(produced, stage)
                atomic_replace(stage, dest)
        names = [n for n in (meta.get("alts") or {}).get(role) or [] if n != alt]
        meta.setdefault("alts", {})[role] = names + [alt]
        if alt_geo:
            meta.setdefault("geometry", {}).setdefault("alts", {})[f"{role}{ALT_SEPARATOR}{alt}"] = alt_geo
        meta.setdefault("source", {}).setdefault("alt_takes", {})[f"{role}{ALT_SEPARATOR}{alt}"] = \
            {"file": alt_name, "take": alt_take}
        with sibling_stage(sidecar) as stage:
            stage.write_text(json.dumps(meta, indent=1), encoding="utf-8")
            atomic_replace(stage, sidecar)
        reload_clip_caches()
    logger.info("clip alt imported: %s take %s -> %s%s (%s, %.1fs)", alt_name, alt_take,
                f"{cset}/" if cset else "", stem, target, res.get("seconds") or 0.0)
    return {"kind": kind, "role": role, "alt": alt, "set": cset, "target": target,
            "file": f"{stem}.fbx", "alts": meta["alts"], "drift_m": {r: round(d, 4) for r, d in drift.items()},
            "orient_bakes_replayed": len(bakes), "seconds": res.get("seconds") or 0.0}


def _prepare_source(path: Path, take: Optional[int], *, name: Optional[str] = None,
                    src_family: str = "") -> Tuple[str, Dict[str, Any]]:
    """Probe a source and prepare its take from an inbox or staged path."""
    name = path.name if name is None else name
    family = _cached_probe(path).get("skeleton_family")
    if not family:
        raise ClipImportError(
            f"{name}: unknown rig — no bone map matches its node names "
            f"(known: {', '.join(sorted(SIGNATURES))})")
    if src_family and family != src_family:
        raise ClipImportError(
            f"{name} carries a {family} rig, the other half is "
            f"{src_family} — both halves of a pair have to come from the "
            "same rig")
    return family, _prepare_take(path, take, name=name)


def _prepare_rest(path: Path, take: Optional[int], src_family: str, *,
                  name: Optional[str] = None,
                  allow_multiple: bool = False) -> Dict[str, Any]:
    """Require a reference pose on the source rig and prepare its take."""
    name = path.name if name is None else name
    family = _cached_probe(path).get("skeleton_family")
    if not family:
        raise ClipImportError(
            f"{name}: unknown rig — the reference pose's rig family "
            f"could not be identified from its node names "
            f"(known: {', '.join(sorted(SIGNATURES))})")
    if family != src_family:
        raise ClipImportError(
            f"{name} carries a {family} rig, but the clip is "
            f"{src_family} — a reference pose has to come from the SAME "
            "rig as the animation")
    return _prepare_take(path, take, name=name, allow_multiple=allow_multiple)


def _prepare_job(kind, paths_in, take_specs, names, rest_path, rest_spec, *,
                    rig=None, fps=30, start_s=0.0, end_s=None,
                    root_motion="strip", loop_s=None, loops=None,
                    offsets_m=None, speed=1.0, yaw_deg=0.0, level_head=False):
    """Build the shared conversion job for inbox and staged sources."""
    rig = Path(rig) if rig else cmu_import.default_rig()
    if not rig.is_file():
        raise ClipImportError(f"rig not found: {rig} "
                              "— see shared/models/rig/README.md")

    inputs: Dict[str, Path] = {"rig": rig}
    roles = list(CLIP_ROLES[:len(paths_in)]) if len(paths_in) >= 2 else []
    sources: List[str] = []
    if roles:
        # Every role out of ONE pack file is the normal case for a scene, and
        # then the file travels once: the runner copies every input into the
        # job directory and Blender imports every path it is given, so naming
        # it twice would copy and import the same bytes twice. ``sources``
        # says per role which slot carries its file.
        for role, path in zip(roles, paths_in):
            slot = next((k for k, v in inputs.items() if k != "rig" and v == path), "")
            if not slot:
                slot = f"src_{role}"
                inputs[slot] = path
            sources.append(slot)
    else:
        inputs["src"] = paths_in[0]
    offsets: Dict[str, List[float]] = {}
    for role, raw in (offsets_m or {}).items():
        if role not in roles:
            raise ClipImportError(f"offsets_m names role '{role}' — the import has "
                                  f"{', '.join(roles) or 'no roles'}")
        try:
            vec = [float(v) for v in raw][:3]
        except (TypeError, ValueError):
            raise ClipImportError(f"offsets_m.{role} must be [side, up, forward] numbers")
        if len(vec) != 3 or not all(math.isfinite(v) and abs(v) <= 5 for v in vec):
            raise ClipImportError(f"offsets_m.{role} must be three numbers from -5 to 5 m")
        if any(vec):
            offsets[role] = vec
    # A reference pose that IS one of the sources travels as a take index, not
    # as a second copy of the same file: the runner copies every input into the
    # job directory, so passing it twice would copy a pack file twice and make
    # Blender import it twice — measured at 6.5 s and 850 MB per import.
    rest_from = ""
    if rest_path is not None:
        same = [key for key, val in inputs.items()
                if key != "rig" and val == rest_path]
        if same:
            rest_from = same[0]
        else:
            inputs["rest"] = rest_path

    params = {"kind": kind, "fps": int(fps), "start_s": float(start_s or 0.0),
              "end_s": end_s, "anchor_s": None,
              "root_motion": root_motion if len(paths_in) == 1 else "strip",
              "loop_s": loop_s if len(paths_in) == 1 else None,
              # declared cycle: the caller's word, else what the source
              # CALLS itself — the take name for a pack file, the file name
              # for a single-take export ("…_Loop0" is how packs mark cycles).
              "loops": bool(loops) if loops is not None
              else any("loop" in (s["take_name"] or n).lower()
                       for s, n in zip(take_specs, names)),
              "takes": take_specs,
              "rest_take": rest_spec,
              "rest_from": rest_from,
              "rest_name": rest_path.name if rest_path is not None else "",
              "roles": roles, "sources": sources, "offsets_m": offsets,
              "role_gender": role_gender_from_names(
                  [s["take_name"] or n for s, n in zip(take_specs, names)]),
              "speed": float(speed or 1.0), "yaw_deg": float(yaw_deg or 0.0),
              "level_head": bool(level_head),
              "bone_map": "auto", "source_name": names}

    st = runner.status()
    if not st["executable"]:
        raise ClipImportError("no Blender executable found "
                              "(image_generation.blender_executable)")
    return inputs, params


def import_source(kind: str, src: Path, rest: Optional[Path], *, out_dir: Path,
                  loop_s: Optional[float], root_motion: str = "strip",
                  fps: int = 30, timeout_s: int = 900,
                  source_extra: Optional[Dict] = None) -> Dict[str, Any]:
    """Import a staged solo source without cache reloads. ``rest`` is a
    reference pose on the SOURCE's rig; ``None`` imports without one, like an
    inbox import with no reference pose (a SOMA BVH from MotionBricks)."""
    kind = cmu_import.validate_kind(kind)
    root_motion = cmu_import.validate_root_motion(root_motion, loop_s)
    src, out = Path(src), Path(out_dir)
    rest = Path(rest) if rest is not None else None
    # A BVH holds exactly one motion and Blender names its action after the
    # file, not after the probe's take name — select it like the inbox does
    # (no take), which skips the name check that refused every BVH.
    family, take_spec = _prepare_source(src, None if src.suffix.lower() == ".bvh" else 0)
    take_specs = [take_spec]
    rest_spec = _prepare_rest(rest, None, family, allow_multiple=True) if rest is not None else {}
    inputs, params = _prepare_job(
        kind, [src], take_specs, [src.name], rest, rest_spec,
        fps=fps, root_motion=root_motion, loop_s=loop_s)
    out.mkdir(parents=True, exist_ok=True)
    res = _run_source(inputs, params, out, timeout_s)
    sidecar = out / f"{kind}.json"
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    if source_extra:
        meta.setdefault("source", {}).update(source_extra)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=out, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(meta, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, sidecar)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return {"kind": kind, "fbx": out / f"{kind}.fbx",
            "sidecar": sidecar, "meta": meta}


def _run_source(inputs, params, out, timeout_s):
    """Run the shared FBX conversion and translate runner failures."""
    import tempfile
    import shutil
    from app.core.http_files import atomic_replace, sibling_stage
    with tempfile.TemporaryDirectory(prefix=".clip-import-", dir=out) as temporary:
        res = runner.run("fbx_clip", inputs=inputs, params=params, out_dir=Path(temporary),
                         timeout_s=timeout_s)
        if not res["ok"]:
            raise ClipImportError(str(res.get("error") or "blender run failed"))
        for slot, name in (res.get("outputs") or {}).items():
            source = Path(name)
            target = out / source.name
            with sibling_stage(target) as stage:
                shutil.copy2(source, stage)
                atomic_replace(stage, target)
            res["outputs"][slot] = str(target)
        return res
