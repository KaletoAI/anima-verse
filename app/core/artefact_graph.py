"""The artefact graph of one character — every derived 3D file, its parents,
the roots, and the ONE collector that deletes what no root reaches (plan
``docs/superpowers/plans/2026-11-10-outfit-body-mesh-mode.md``, Task 3).

WHY. A character's derived files form chains: base → texture body / outfit
body → fits per body → assemblies. Every delete path used to remove its own
link and leave the rest of the chain behind (an item delete purged the outfit
models but none of its fits, a base change left every outfit body of the old
base on disk, a crashed run left its whole stage). Here the chain is computed
once, from the files themselves, and every delete path runs the same walk.

SCOPE. The three derived roots of a character directory: ``model3d/``,
``model_refs/`` and ``garments/``. Images, outfit pictures, expressions and
soul files are not derived 3D artefacts and are never touched.

NODES (the report key in brackets; a file belongs to exactly one node):

* outfit ``<sig>`` — an outfit combination (md5[:12], pose-state refs
  ``<sig>-p…``, retired forks ``-s…``): refs ``model_refs/{tpose*,pose}_<sig>``
  (+ ``drafts/``), the model group ``model3d/[<tier>/]<sig>.*`` incl.
  ``assembled/`` (the garment assembly) and ``rollback/<sig>/``. Category
  ``refs`` / ``meshes`` (two nodes, one key).
* base ``base<8hex>`` — a base body, same layout (+ ``covered/``).
* body ``ob<8hex>`` — an outfit body (a stored SHAPE, ``figure.shape_key``),
  same layout; parent record ``outfit_body {body_id, shape_key,
  base_signature, built_for, …}`` in its sidecars.
* texture ``texture:<tsig>`` — the texture store: dressed views
  ``model_refs/texture/[drafts/]`` + the texture body ``model3d/texture/``;
  parent ``base_signature`` in its sidecars.
* garment ``garment:<item>_<fsig>`` — the shared garment files of one
  fingerprint (images, raw, prepared) and its fit on the BASE body (fit,
  ``low/``, ``failed/``); parents item + fsig (fsig contains the
  base signature).
* layer ``layer:<item>_<fsig>_<lsig>`` — ONE layered fit of that base-body
  group (``layers/``, ``layers/low/``, its record; ``garment_layers``);
  parents item, fsig, lsig, the garment key and ``inner`` = the items its
  record names under it. Reachable with its garment group unless an inner
  piece no longer exists: a boot's layered trousers go with the boot (boots
  spec 2026-11-11 § 12, G5). On an outfit body the layers stay inside the
  body-fit node.
* body fit ``bodyfit:<body>:<item>_<fsig>`` — the same parts on an outfit
  body: ``garments/bodies/<body>/…``; parents the body and ``garment:<item>_<fsig>``.
* HairDeck job ``hairdeck:<item>_<hsig>`` — the folder ``garments/raw/<item>_<hsig>/``.
* temp ``temp:<path>`` — a dot-named entry anywhere below the three roots:
  a ``.process-*`` stage, a ``.fitgate_*`` / ``.fitref_*`` / ``.viewref_*``
  work folder, a ``.tmp`` write. A process that dies leaves them behind.
* ``face_view`` — ``model_refs/face_view.*`` (from the profile picture): a root.

Anything else below the three roots is ``unknown``: listed, never deleted.

ROOTS: the worn outfit; the outfit combinations the character can still
produce (``outfit_cache_gc``'s outfit rule — manifest re-sign against the
inventory, else the reachable set over it; what the outfit batch pre-builds,
saved outfit sets included); the CURRENT base signature (none for a
non-humanoid; unknown = nothing base-derived is judged); the OWNED garments —
equipped, every owned hairstyle worn or not (Ruling A59b), held own-mesh
pieces — with their current fsig (``outfit_cache_gc._garment_roots``, R11
served fit included). No mode: a worn piece's mode is on its item and
enters the predicted keys below.

REACHABILITY (one function each, ``_judge``):

* outfit: the outfit rule; the worn one always.
* base: exactly the current base signature.
* texture: the CURRENT texture of a live outfit (``_current_textures``:
  the tsig its stored dressed front still builds — base view, fits and
  own-mesh flags unchanged since — or the texture key its pieces predict
  now, ``figure.predicted_keys``) and no sidecar of it names another base
  than the current one. A tsig a live outfit's sidecars only NAME is
  outdated (``OUTDATED_TEXTURE``, parent ``built_on``): the piece text, a
  piece's mode or a fit changed, so its next build makes another one, and
  the served model never reads the store (it is a copy of the texture body;
  on a shape it stands on the outfit body, which its ``body_id`` keeps
  below).
* body: its record names the CURRENT base AND either its key is the shape
  key a live outfit predicts NOW (``figure.predicted_keys`` under the items'
  modes — plan 2026-11-12-unified-worn-pieces Task 5), or a live outfit
  model still names it as ``body_id`` (its assembly still needs the body
  fits), or the shape of the outfit it was built for cannot be computed
  (kept, never deleted on a guess). A body still under its old
  texture-keyed id (not re-keyed at boot, ``figure_migration``) is
  predicted by nothing: stale, it goes unless a live model names it. Off
  the pipeline nothing is in a body, so only the named clause holds.
* garment: ``_garment_roots`` (current fsig, served fit, newest accepted per
  method). Body fit: its body AND its garment group are reachable.
* HairDeck job: its item is kept and the hsig is the item's current one or
  is named by a kept fit (``inputs.hsig``: a refit needs the seed files).
* refit before re-render (``garment_source``): a piece refitted onto a new
  base carries COPIES of its source (image finals, prepared mesh, the base
  views they were made on: ``images/{item}_{fsig}_base_{view}.png``) in its
  CURRENT group, so the kept source is reachable through the current fsig
  like any own file, and the group it was copied from (the old base's) is
  named by nothing — it goes with the old base.
* temp: younger than ``TEMP_GRACE_S`` or a live stage of this process
  (``model3d.active_stages``).

RULINGS.

* BASE REGENERATED: a new base signature makes everything derived from the
  old one unreachable at once — base group, its textures, its outfit bodies
  and their body fits. Never served stale: an outfit body is never served
  itself (an outfit model is a copy of it) and a new base signature means a
  new tsig, so a new body id — the old body could never be reused. A base
  MODEL regenerated under the same signature keeps the bodies (own mesh +
  rig, Task 1 ruling); fits are refitted in place (same names). Base fits of
  an older fingerprint follow R11 (served until the new fit is accepted).
* MODE: a piece's mode is part of the predicted keys. A mode change makes
  the shape (and texture) the outfit stood on unreachable once no live
  outfit model names it any more — but switching back and forth stays FREE
  (Ruling 5a, plan 2026-11-12-unified-worn-pieces; ruling 2026-11-10 and the
  spec's "Reuse, not rebuild"): an outfit body of the current base whose
  outfit (``built_for``) is still live is ``STORED_NOT_NEEDED``, and a
  texture body only a live outfit names is ``OUTDATED_TEXTURE``. By decision
  E2 (2026-11-28), the stored plain-body sets of the heads of all OWNED
  hairstyles (``base_body.stored_head_bases``) are likewise
  ``STORED_NOT_NEEDED`` with everything on them: outfit bodies and texture
  bodies naming a head base, body fits on those outfit bodies (via
  ``_protect``), and garment / hair fits made on a head base or its model
  (in ``outfit_cache_gc._garment_roots`` a HairDeck / HAAR hairstyle's current
  fsig already hashes the bald base via ``without_worn_hair``, and footwear's
  fsig has no base, while a clothing piece's fsig hashes ``bsig`` +
  ``base_images`` and ``accepted_fit`` / ``newest_accepted_fits`` filter by
  ``base_model_sha256``; ``_head_garment_keep`` collects those groups on
  ``head_bases`` so they, their layered fits and any HairDeck / HAAR jobs only
  they name are judged ``STORED_NOT_NEEDED`` too). An
  AUTOMATIC collect (``collect_quietly``: the hooks and the daily sweep,
  ``automatic=True``) never deletes those, nor the fits on such a body
  (protected ``"stored"``); only a collect a person asked for does (the
  improvements cleanup, the admin route, the Figure tab's Delete). Bodies
  the boot re-key left stale under their old ids follow the same rule.
  ``figure.stored_unneeded`` lists them.
  The same holds for a piece's own mesh (review 2026-12-25): a piece the character still holds that left own mesh /
  shell for another mode (``Roots.left_items``) keeps its fingerprint groups, layered fits and body fits as
  ``STORED_NOT_NEEDED`` (footwear: its shoe source too, ``footwear_source.collect``), so entering the mode again
  costs no job; only a cleanup a person asks for removes them, and a piece the character no longer holds keeps
  nothing. Ruling A63: ``own_mesh_files`` counts, before the switch, what such a cleanup would then take and what
  making it again costs (the Wardrobe's mode select asks first).

SAFETY. Never deleted: what is running — a live model stage of the
signature, an open hub operation on it (``hub_ops`` subject
``model3d:<char>:<sig>``), the base model / outfit body run in progress
(``base_body`` status), an outfit body whose build lock
(``keyed_lock("outfit_body", …)``) another thread holds, a garment item with
a run or a queued run, the fits of a body being fitted
(``keyed_lock("garment_body_fit", …)``) —, the worn combination (the model
served for it; a "nearest" stand-in served for an outfit without a model is
judged like any outfit — gone, the serving chain picks the next nearest), and
(sweep only) any node with a file younger than ``GRACE_S``, and (automatic
collects only) what is stored but not needed now (MODE above). Every judgement that cannot
be computed (an exception in the inventory, the base, the garment roots, a
reachable set over ``REACHABLE_BUDGET_S``) keeps everything it would have
judged. An outfit entry WITHOUT a manifest is the only one that needs the
reachable set; a key not shaped like a signature never does. An automatic
collect (hooks, sweep) runs under ``HOOK_BUDGET_S`` and deletes nothing when
it overruns. Deletion takes the model locks of the signature (``model3d`` →
``model3d_publication``, the order of a publication). One summary log line
per collect, with its duration.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from app.core.log import get_logger

logger = get_logger("artefact_graph")

#: A node with a file younger than this is skipped by the automatic sweep
#: (an explicit delete ignores it): a run may be writing the next file of it.
GRACE_S = 10 * 60
#: A dot-named work folder younger than this is never removed. A live stage
#: of THIS process is protected by registration; the grace covers a stage of
#: another process (a script) and the short-lived work folders.
TEMP_GRACE_S = 24 * 3600
#: Wall-clock budget of the reachable-set enumeration (only an outfit entry
#: WITHOUT a manifest needs it). One signature costs ~1.5 ms, a wardrobe of a
#: million combinations ~25 minutes; past the budget the entries it would
#: have judged are kept ("undetermined").
REACHABLE_BUDGET_S = 5.0
#: Budget of one automatic collect (a delete-path hook, the daily sweep):
#: past it the judgement is abandoned and NOTHING is deleted.
HOOK_BUDGET_S = 30.0

ROOT_DIRS = ("model3d", "model_refs", "garments")
CATEGORIES = ("refs", "meshes", "garments", "textures", "body_fits", "hairdeck", "temp")

_OUTFIT_BODY_RE = re.compile(r"ob[0-9a-f]{8}")
_BASE_SIG_RE = re.compile(r"base[0-9a-f]{8}")
_HAIRDECK_DIR_RE = re.compile(r"(?P<item>[A-Za-z0-9][A-Za-z0-9_-]*)_(?P<hsig>[0-9a-f]{12})")


@dataclass
class Node:
    key: str
    kind: str        # outfit | base | body | texture | garment | body_fit | hairdeck | temp | face_view
    category: str    # report bucket (CATEGORIES), "" for face_view
    files: List[Path] = field(default_factory=list)
    dirs: List[Path] = field(default_factory=list)   # owned folders, removed whole when empty after
    parents: Dict[str, Any] = field(default_factory=dict)
    reachable: bool = True
    reason: str = ""
    protected: str = ""

    def size(self) -> int:
        total = 0
        for p in self.files:
            try:
                total += p.stat().st_size
            except OSError:
                pass
        return total

    def newest_mtime(self) -> float:
        """Newest mtime of the node's files (a temp node: its folder too —
        an empty stage of a run that just started is young)."""
        newest = 0.0
        for p in list(self.files) + (list(self.dirs) if self.kind == "temp" else []):
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                pass
        return newest


@dataclass
class Roots:
    worn: str = ""
    #: Ruling A13b: the DRESSED state's signature of a free-text wardrobe (``model_refs.free_text_dressed_signature``)
    #: — kept like the worn one, so an undressed temporary NPC keeps its dressed figure; "" for everyone else. The
    #: other direction needs no root: undressed, the figure IS the plain body (served as "base"), which is kept anyway
    free_text_dressed: str = ""
    #: the current base signature; "" = none (non-humanoid), None = unknown
    base: Optional[str] = None
    #: non-current stored base signatures of owned hairstyles' heads; None = unknown
    head_bases: Optional[Set[str]] = field(default_factory=set)
    #: item ids in the inventory; None = unreadable (no outfit is judged then)
    owned: Optional[Set[str]] = field(default_factory=set)
    #: garment keys kept (``garment:<item>_<fsig>``), None = not computable
    garment_keep: Optional[Set[str]] = None
    #: extra garment keys kept only on ``head_bases`` (``STORED_NOT_NEEDED``), None = unknown
    head_garment_keep: Optional[Set[str]] = field(default_factory=set)
    garment_items: Set[str] = field(default_factory=set)
    #: held outfit pieces in a mode without a mesh of their own: garment files of theirs are ``STORED_NOT_NEEDED``
    left_items: Set[str] = field(default_factory=set)
    #: the kept hair items (every owned hairstyle); their current hsig is computed only when a
    #: HairDeck job folder exists (``_hair_hsig``)
    hair_items: Set[str] = field(default_factory=set)
    running_sigs: Set[str] = field(default_factory=set)
    running_items: Set[str] = field(default_factory=set)
    #: why the work in progress could not be read completely ("" = it could): then nothing is deleted
    running_unknown: str = ""
    reachable: Optional[Callable[[], Set[str]]] = None
    #: why the reachable set could not be computed ("" = it could / was not needed)
    undetermined: str = ""
    #: the roots on the character's saved body from sliders; None = it has none
    sliders: Optional["Roots"] = None


#: ``collect``'s ``aborted`` (and ``running_state``'s ``unknown``) when the work in progress cannot be read.
RUNNING_UNKNOWN = "cannot tell what is running — nothing deleted; unreadable: "


class GcOverBudget(RuntimeError):
    """A collect ran past its deadline — abandoned, nothing deleted."""


@dataclass
class Analysis:
    character: str
    roots: Roots
    nodes: List[Node]
    unknown: List[Path]


# --- Scan -----------------------------------------------------------------------

def _char_dir(character_name: str) -> Path:
    from app.models.character import get_character_dir
    return get_character_dir(character_name)


def _walk(root: Path) -> Tuple[List[Path], List[Path]]:
    """``(files, temp entries)`` below ``root``: a dot-named entry is a temp
    entry and is not descended into."""
    files: List[Path] = []
    temps: List[Path] = []
    if not root.is_dir():
        return files, temps
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.name.startswith("."):
                temps.append(p)
            elif p.is_dir() and not p.is_symlink():
                stack.append(p)
            elif p.is_file() or p.is_symlink():
                files.append(p)
    return files, temps


def _tree_files(path: Path) -> List[Path]:
    if path.is_file() or path.is_symlink():
        return [path]
    return [p for p in sorted(path.rglob("*")) if p.is_file() or p.is_symlink()]


def _sig_kind(signature: str) -> str:
    """``body`` / ``base`` / ``outfit`` — or "" for a name no producer of
    this code writes (a hand-placed test model ``s1ap.glb``): its files stay
    ``unknown``, listed and never deleted."""
    if _OUTFIT_BODY_RE.fullmatch(signature):
        return "body"
    if _BASE_SIG_RE.fullmatch(signature):
        return "base"
    from app.core.model_refs import neutral_signature
    from app.core.outfit_cache_gc import _OUTFIT_SIG_RE
    return "outfit" if _OUTFIT_SIG_RE.fullmatch(neutral_signature(signature)) else ""


def scan(character_name: str) -> Tuple[List[Node], List[Path]]:
    """Every node of the character's three derived roots + the unknown files."""
    from app.core import garment_store, outfit_cache_gc as ocg
    root = _char_dir(character_name)
    nodes: List[Node] = []
    for category, files_of in (("refs", ocg._ref_files), ("meshes", ocg._mesh_files)):
        for signature, files in files_of(character_name).items():
            # A dot-named file (an atomic write in flight) is a temp entry, never a signature's.
            files = [p for p in files if not p.name.startswith(".")]
            kind = _sig_kind(signature) if signature and not signature.startswith(".") else ""
            if files and kind:
                nodes.append(Node(signature, kind, category, files))
    rollback = root / "model3d" / "rollback"
    for node in nodes:
        if node.category == "meshes" and (rollback / node.key).is_dir():
            node.dirs.append(rollback / node.key)
    for tkey, files in ocg._texture_files(character_name).items():
        nodes.append(Node(tkey, "texture", "textures", list(files),
                          parents={"texture_signature": tkey[len(ocg.TEXTURE_KEY_PREFIX):]}))
    bodies_root = garment_store._root(character_name) / garment_store.BODIES_DIR
    for (item_id, fsig), files in garment_store.stored_groups(character_name).items():
        by_body: Dict[str, List[Path]] = {}
        for p in files:
            by_body.setdefault(garment_store.body_of(p), []).append(p)
        for body, body_files in sorted(by_body.items()):
            gkey = ocg._garment_key(item_id, fsig)
            if not body:
                layers = garment_store.PART_DIRS["layer"]
                by_lsig: Dict[str, List[Path]] = {}
                plain: List[Path] = []
                for p in body_files:
                    if p.parent.name == layers or (p.parent.name == "low" and p.parent.parent.name == layers):
                        by_lsig.setdefault(p.stem[len(f"{item_id}_{fsig}_"):], []).append(p)
                    else:
                        plain.append(p)
                # Ruling A79: the group's "Use this" snapshot (its Undo) goes with the group.
                from app.core import garment_use_undo
                undo = garment_use_undo.undo_dir(character_name, item_id, fsig)
                undo_dirs = [d for d in (undo, undo.with_name(f"{undo.name}.pending")) if d.is_dir()]
                plain += [f for d in undo_dirs for f in sorted(d.rglob("*")) if f.is_file()]
                nodes.append(Node(gkey, "garment", "garments", plain, dirs=undo_dirs,
                                  parents={"item_id": item_id, "fsig": fsig}))
                for lsig, lfiles in sorted(by_lsig.items()):
                    inner: List[str] = []
                    for p in lfiles:
                        if p.suffix == ".json" and p.parent.name == layers:
                            rec_inner = _json(p).get("inner")
                            inner = sorted(str(k) for k in rec_inner) if isinstance(rec_inner, dict) else []
                    nodes.append(Node(f"layer:{item_id}_{fsig}_{lsig}", "layer", "garments", lfiles,
                                      parents={"item_id": item_id, "fsig": fsig, "lsig": lsig, "garment": gkey,
                                               "inner": inner}))
            else:
                nodes.append(Node(f"bodyfit:{body}:{item_id}_{fsig}", "body_fit", "body_fits", body_files,
                                  dirs=[bodies_root / body],
                                  parents={"item_id": item_id, "fsig": fsig, "body_id": body,
                                           "garment": gkey}))
    raw = garment_store._root(character_name) / garment_store.PART_DIRS["raw"]
    if raw.is_dir():
        for folder in sorted(raw.iterdir()):
            match = _HAIRDECK_DIR_RE.fullmatch(folder.name)
            if not match or not folder.is_dir() or folder.is_symlink():
                continue
            files = [p for p in _tree_files(folder)
                     if not any(part.startswith(".") for part in p.relative_to(folder).parts)]
            nodes.append(Node(f"hairdeck:{folder.name}", "hairdeck", "hairdeck", files, dirs=[folder],
                              parents={"item_id": match.group("item"), "hsig": match.group("hsig")}))
    face = [p for p in sorted((root / "model_refs").glob("face_view.*")) if p.is_file()]
    if face:
        nodes.append(Node("face_view", "face_view", "", face))
    all_files: List[Path] = []
    for name in ROOT_DIRS:
        files, temps = _walk(root / name)
        all_files += files
        for temp in temps:
            nodes.append(Node(f"temp:{temp.relative_to(root).as_posix()}", "temp", "temp",
                              _tree_files(temp), dirs=[temp] if temp.is_dir() else []))
    claimed = {p for n in nodes if n.kind != "temp" for p in n.files}
    unknown = [p for p in all_files if p not in claimed]
    return nodes, unknown


# --- Roots ----------------------------------------------------------------------

def running_keys(character_name: str) -> Tuple[Set[str], Set[str]]:
    """``(signatures, garment items)`` with work in progress for the character — what could be read
    (``running_state`` says whether that is everything)."""
    sigs, items, _unknown = running_state(character_name)
    return sigs, items


def running_state(character_name: str) -> Tuple[Set[str], Set[str], str]:
    """``(signatures, garment items, unknown)`` with work in progress for the character. ``unknown`` names
    the registries that could not be read ("" = all were): the sets are then incomplete, and a run that is
    not in them may still be writing — every deleting caller deletes NOTHING then (``collect``,
    ``delete_body``)."""
    sigs: Set[str] = set()
    items: Set[str] = set()
    unread: List[str] = []
    try:
        from app.core import model3d
        for _path, (name, sig) in model3d.active_stages().items():
            if name == character_name and sig:
                sigs.add(str(sig))
    except Exception:
        logger.exception("Artefact GC %s: stage registry unreadable", character_name)
        unread.append("stage registry")
    try:
        from app.core import base_body
        with base_body._status_lock:
            model_sig = base_body._model_running.get(character_name)
            outfit_sigs = [sig for (name, _stage), sig in base_body._outfit_running.items()
                           if name == character_name]
        sigs.update(s for s in [model_sig, *outfit_sigs] if s)
    except Exception:
        logger.exception("Artefact GC %s: base body status unreadable", character_name)
        unread.append("base body status")
    try:
        from app.core import hub_ops
        prefix = f"model3d:{character_name}:"
        for op in hub_ops.list_ops():
            if op.status in (hub_ops.RUNNING, hub_ops.DEFERRED) and str(op.subject or "").startswith(prefix):
                sigs.add(str(op.subject)[len(prefix):])
    except Exception:
        logger.exception("Artefact GC %s: hub operations unreadable", character_name)
        unread.append("hub operations")
    try:
        from app.core import garment_store, garments
        with garment_store._status_lock:
            items.update(item for (name, item) in garment_store._running if name == character_name)
        with garments._lock:
            items.update(job.item_id for job in garments._queues.get(character_name, ()) or ())
            items.update(garments._side.get(character_name) or ())   # refits beside the FIFO (Ruling A30)
    except Exception:
        logger.exception("Artefact GC %s: garment runs unreadable", character_name)
        unread.append("garment runs")
    return sigs, items, (RUNNING_UNKNOWN + ", ".join(unread)) if unread else ""


def compute_roots(character_name: str) -> Roots:
    """The roots of the character (module docstring): those of the picture way, and in ``sliders`` those of its saved
    body from sliders. Whichever way is active, the other one's body and what is built on it would read as older, and
    going back would cost its hub jobs again — so both are judged (``analyse``)."""
    from app.core import body_shape
    from app.models.character import get_character_profile
    with body_shape.forced(body_shape.PICTURE):
        roots = _compute_roots(character_name)
    if body_shape.stored_identity(get_character_profile(character_name) or {}):
        with body_shape.forced(body_shape.SLIDERS):
            roots.sliders = _compute_roots(character_name)
    return roots


def _compute_roots(character_name: str) -> Roots:
    from app.core import outfit_cache_gc as ocg
    roots = Roots()
    roots.worn = ocg._worn_signature(character_name)
    try:
        from app.core.model_refs import free_text_dressed_signature
        from app.models.character import get_character_profile
        dressed = free_text_dressed_signature(character_name, get_character_profile(character_name) or {})
        roots.free_text_dressed = "" if dressed == roots.worn else dressed
    except Exception:  # noqa: BLE001 — unknown: the dressed state is only not protected beyond today's rule
        logger.exception("Artefact GC %s: free-text dressed signature unavailable", character_name)
    roots.base = ocg._current_base_signature(character_name)
    try:
        from app.core import base_body
        roots.head_bases = base_body.stored_head_bases(character_name) - ({roots.base} if roots.base else set())
    except Exception:
        logger.exception("Artefact GC %s: head bases unavailable — non-current bases not judged", character_name)
        roots.head_bases = None
    try:
        from app.models.inventory import get_character_inventory
        entries = (get_character_inventory(character_name) or {}).get("inventory") or []
        roots.owned = {str(e.get("item_id") or "") for e in entries if e.get("item_id")}
    except Exception:
        logger.exception("Artefact GC %s: inventory unreadable — no outfit is judged", character_name)
        roots.owned = None
    garment = ocg._garment_roots(character_name)
    if garment is not None:
        roots.garment_keep, roots.garment_items, roots.hair_items = garment
        try:
            from app.core import garment_set
            from app.models.inventory import get_item
            roots.left_items = {i for i in garment_set.held_outfit_pieces(character_name)
                                if garment_set.garment_kind_of(get_item(i)) is None}
        except Exception:
            logger.exception("Artefact GC %s: held pieces unreadable — no garment is judged", character_name)
            roots.garment_keep = None
    if roots.head_bases is None:
        roots.head_garment_keep = None
    elif roots.head_bases and roots.garment_keep is not None:
        head_keep = ocg._head_garment_keep(character_name, roots.head_bases)
        roots.head_garment_keep = (head_keep - roots.garment_keep) if head_keep is not None else None
    roots.running_sigs, roots.running_items, roots.running_unknown = running_state(character_name)
    memo: List[Set[str]] = []

    def reachable() -> Set[str]:
        # Computed at most once per analysis; a refusal is remembered so the
        # next manifest-less entry does not pay the budget again.
        if roots.undetermined:
            raise ValueError(roots.undetermined)
        if not memo:
            started = time.monotonic()
            try:
                memo.append(ocg.reachable_signatures(character_name,
                                                     deadline=started + REACHABLE_BUDGET_S))
            except ValueError as exc:
                roots.undetermined = str(exc)
                logger.warning("Artefact GC %s: reachable set not computed (%s) — "
                               "outfit entries without a manifest are kept", character_name, exc)
                raise
            logger.info("Artefact GC %s: reachable set of %d signature(s) in %.1f s",
                        character_name, len(memo[0]), time.monotonic() - started)
        return memo[0]
    roots.reachable = reachable
    return roots


# --- Judgement ------------------------------------------------------------------

def _json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _outfit_valid(character_name: str, node: Node, roots: Roots) -> bool:
    """``outfit_cache_gc``'s outfit rule for one outfit node."""
    from app.core import outfit_cache_gc as ocg
    if node.category == "meshes":
        if not ocg._has_top_model(node.key, node.files):
            return False
        from app.core.model3d import _stored_manifest
        manifest = _stored_manifest(character_name, node.key)
    else:
        manifest = ocg.read_manifest(ocg._sidecar_of(node.files) or Path("/nonexistent"))
    return ocg._entry_valid(node.key, manifest, roots.owned, roots.reachable, character_name)


def _outfit_sidecars(root: Path, signature: str) -> List[Path]:
    """The sidecars that speak for an outfit combination: its model and its
    T-pose refs (top level)."""
    out = [root / "model3d" / f"{signature}.json"]
    out += sorted((root / "model_refs").glob(f"tpose*_{signature}.json"))
    return [p for p in out if p.is_file()]


def _body_record(root: Path, body_id: str) -> Dict[str, Any]:
    for path in (root / "model3d" / f"{body_id}.json", root / "model3d" / "unrigged" / f"{body_id}.json",
                 root / "model3d" / "prerig" / f"{body_id}.json", root / "model_refs" / f"tpose_{body_id}.json"):
        record = _json(path).get("outfit_body")
        if isinstance(record, dict):
            return record
    for path in sorted((root / "model_refs").glob(f"tpose_*_{body_id}.json")):
        record = _json(path).get("outfit_body")
        if isinstance(record, dict):
            return record
    return {}


def _hair_hsig(character_name: str, item_id: str) -> str:
    """The item's current HairDeck fingerprint, "" when it cannot be computed
    (its jobs are kept then)."""
    try:
        from app.core import garment_store
        return garment_store.garment_hsig(character_name, item_id)
    except Exception:  # noqa: BLE001 — unknown hsig: never delete on a guess
        logger.exception("Artefact GC %s: HairDeck fingerprint of %s unavailable", character_name, item_id)
        return ""


def _hair_ssig(character_name: str, item_id: str) -> str:
    """The item's current HAAR fingerprint (its strand folder ``raw/{item}_{ssig}``), "" when it cannot be
    computed (its jobs are kept then)."""
    try:
        from app.core import garment_store
        return garment_store.garment_ssig(character_name, item_id)
    except Exception:  # noqa: BLE001 — unknown ssig: never delete on a guess
        logger.exception("Artefact GC %s: HAAR fingerprint of %s unavailable", character_name, item_id)
        return ""


def _check_deadline(deadline: Optional[float], character_name: str) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise GcOverBudget(f"artefact GC of {character_name} over its time budget")


#: Body reason (``_judge`` step 3): a live outfit predicts this shape key now.
SHAPE_OF_LIVE_OUTFIT = "shape of a live outfit"
#: Outfit reason: the dressed state of a free-text wardrobe that is undressed now (Ruling A13b).
FREE_TEXT_DRESSED = "dressed state of a free-text wardrobe"
#: Body reason (step 3, unreachable): of the current base, built for an
#: outfit that is still live, but no live outfit predicts or names it now
#: (e.g. its pieces were switched to another mode). Kept by automatic collects.
STORED_NOT_NEEDED = "stored, not needed now"
#: ``Node.protected`` of such a body, its fits and an outdated texture body
#: in an automatic collect (Ruling 5a).
STORED = "stored"
#: Texture reasons (``_judge`` step 4) — the Figure tab's stored list shows them (``figure.stored``).
CURRENT_TEXTURE = "current texture of a live outfit"
OUTDATED_TEXTURE = "outdated: a live outfit was built on it, none would use it now"


def _outfit_manifest(root: Path, signature: str) -> Optional[Dict[str, Any]]:
    """The outfit's ``{pieces, items}``: its model sidecar, else any of its
    reference sidecars; None when none records one."""
    from app.core.outfit_cache_gc import read_manifest
    for sidecar in [root / "model3d" / f"{signature}.json"] + sorted((root / "model_refs").glob(f"*_{signature}.json")):
        manifest = read_manifest(sidecar)
        if manifest is not None:
            return manifest
    return None


def _current_textures(character_name: str, live: Set[str], roots: Roots, named: Dict[str, Set[str]],
                      deadline: Optional[float] = None) -> Tuple[Dict[str, Set[str]], Set[str], Set[str]]:
    """``({tsig: {outfit signature, ...}}, shapes, unsure)`` — the texture
    bodies and the shapes (outfit body keys) the live outfits would be built
    on NOW, and the live outfits whose keys could not be computed. Per live
    outfit (every live combination, the worn one included, by its neutral
    signature): the tsig of its stored dressed front while that front is
    still the build's input (``base_body.front_texture_signature``) and the
    ``figure.predicted_keys`` of its pieces (read-only, under the items'
    modes). A tsig its sidecars only NAME (the stale model of an outfit whose
    piece text, mode or fit changed since) is not current: the served model
    is a copy of its body (``base_body.build_outfit_model``), never reads
    the store again, and its rebuild makes the new key. What cannot be
    computed keeps what the outfit's sidecars name (the base unknown or
    none: all of ``named``; one outfit failing or without a manifest: its
    own, and it is unsure)."""
    if not roots.base:
        # The base unknown keeps every body, none means every body is of an older base.
        return {tsig: set(sigs) for tsig, sigs in named.items()}, set(), set()
    from app.core import base_body, figure
    from app.core.model_refs import current_outfit_state, neutral_signature
    from app.models.character import get_character_profile
    root = _char_dir(character_name)
    named_of: Dict[str, Set[str]] = {}
    for tsig, sigs in named.items():
        for sig in sigs:
            named_of.setdefault(neutral_signature(sig), set()).add(tsig)
    try:
        profile = get_character_profile(character_name) or {}
    except Exception:  # noqa: BLE001 — unknown profile: nothing is judged stale
        logger.exception("Artefact GC %s: profile unreadable — textures judged by name", character_name)
        return ({tsig: set(sigs) for tsig, sigs in named.items()}, set(),
                {neutral_signature(s) for s in live})
    out: Dict[str, Set[str]] = {}
    shapes: Set[str] = set()
    unsure: Set[str] = set()
    for sig in sorted({neutral_signature(s) for s in live}):
        _check_deadline(deadline, character_name)
        tsigs: Set[str] = set()
        try:
            front = base_body.front_texture_signature(character_name, sig, bsig=roots.base, profile=profile)
            if front:
                tsigs.add(front)
            if roots.free_text_dressed and sig == neutral_signature(roots.free_text_dressed):
                # Ruling A13b: the dressed state of an undressed free-text wardrobe — predicted on the profile
                # wearing its outfit text, never on today's (undressed) one, which would predict the plain body.
                from app.core.model_refs import free_text_dressed_profile
                dressed = free_text_dressed_profile(profile)
                if dressed is not None:
                    shape, texture = figure.predicted_keys(character_name, {}, [], bsig=roots.base, profile=dressed)
                    if texture:
                        tsigs.add(texture)
                    if base_body.is_outfit_body_signature(shape):
                        shapes.add(shape)
                    for tsig in tsigs:
                        out.setdefault(tsig, set()).add(sig)
                    continue
            manifest = _outfit_manifest(root, sig)
            if manifest is None and roots.worn and sig == neutral_signature(roots.worn):
                pieces, items, _worn = current_outfit_state(character_name)
                from app.core.model_refs import live_piece_state
                manifest = {"pieces": dict(pieces or {}), "items": list(items or []),
                            "piece_state": live_piece_state(character_name, dict(pieces or {}), profile)}
            if manifest is None:
                tsigs |= named_of.get(sig, set())  # nothing to predict from: kept by name
                unsure.add(sig)
            else:
                shape, texture = figure.predicted_keys(character_name, manifest["pieces"], manifest["items"],
                                                       bsig=roots.base, profile=profile,
                                                       piece_state=dict(manifest.get("piece_state") or {}))
                if texture:
                    tsigs.add(texture)
                if base_body.is_outfit_body_signature(shape):
                    shapes.add(shape)
        except GcOverBudget:
            raise
        except Exception:  # noqa: BLE001 — never delete on a guess
            logger.exception("Artefact GC %s: keys of outfit %s not computable — kept by name", character_name, sig)
            tsigs |= named_of.get(sig, set())
            unsure.add(sig)
        for tsig in tsigs:
            out.setdefault(tsig, set()).add(sig)
    return out, shapes, unsure


def _judge(character_name: str, nodes: List[Node], roots: Roots,
           deadline: Optional[float] = None) -> None:
    """Set ``reachable`` + ``reason`` on every node (module docstring).
    Raises ``GcOverBudget`` once ``deadline`` (``time.monotonic()``) passes."""
    root = _char_dir(character_name)
    # 1. Outfit combinations — the roots every other chain hangs from.
    live: Set[str] = set()
    for node in nodes:
        if node.kind != "outfit":
            continue
        _check_deadline(deadline, character_name)
        if roots.worn and node.key == roots.worn:
            node.reachable, node.reason = True, "worn"
        elif roots.free_text_dressed and node.key == roots.free_text_dressed:
            node.reachable, node.reason = True, FREE_TEXT_DRESSED
        elif roots.owned is None:
            node.reachable, node.reason = True, "inventory unknown"
        else:
            try:
                valid = _outfit_valid(character_name, node, roots)
            except ValueError as exc:
                node.reachable, node.reason = True, f"producibility undetermined: {exc}"
            else:
                node.reachable, node.reason = ((True, "producible outfit") if valid
                                               else (False, "no producible outfit"))
        if node.reachable:
            live.add(node.key)
    if roots.worn:
        live.add(roots.worn)
    if roots.free_text_dressed:
        live.add(roots.free_text_dressed)
    named_tsigs: Dict[str, Set[str]] = {}
    named_bodies: Set[str] = set()
    for sig in sorted(live):
        for sidecar in _outfit_sidecars(root, sig):
            meta = _json(sidecar)
            tsig = meta.get("texture_signature")
            if isinstance(tsig, str) and tsig:
                named_tsigs.setdefault(tsig, set()).add(sig)
            body = meta.get("body_id")
            if sidecar.parent.name == "model3d" and isinstance(body, str) and body:
                named_bodies.add(body)
    # What every live outfit would be built on NOW (``_current_textures``);
    # the tsigs its sidecars name are only what it was built from.
    current_tsigs, live_shapes, unsure = (_current_textures(character_name, live, roots, named_tsigs, deadline)
                                          if any(n.kind in ("texture", "body") for n in nodes)
                                          else ({}, set(), set()))
    live_tsigs = set(current_tsigs)
    # 2. Base bodies.
    for node in nodes:
        if node.kind != "base":
            continue
        if roots.base is None:
            node.reachable, node.reason = True, "base unknown"
        elif roots.base and node.key == roots.base:
            node.reachable, node.reason = True, "current base"
        elif roots.head_bases is None:
            node.reachable, node.reason = True, "base unknown"
        elif node.key in roots.head_bases:
            node.reachable, node.reason = False, STORED_NOT_NEEDED
        else:
            node.reachable, node.reason = False, "older base"
    # 3. Outfit bodies = stored shapes (refs + model group judged once per id).
    from app.core.model_refs import neutral_signature
    body_verdicts: Dict[str, Tuple[bool, str, Dict[str, Any]]] = {}
    for node in nodes:
        if node.kind != "body":
            continue
        if node.key not in body_verdicts:
            record = _body_record(root, node.key)
            parents = {k: record.get(k) for k in ("body_id", "shape_key", "base_signature", "built_for")}
            built_for = record.get("built_for")
            bsig = record.get("base_signature")
            if roots.base is None:
                verdict = (True, "base unknown")
            elif bsig != roots.base:
                if roots.head_bases is None:
                    verdict = (True, "base unknown")
                elif roots.base and isinstance(bsig, str) and bsig in roots.head_bases:
                    verdict = (False, STORED_NOT_NEEDED)
                else:
                    verdict = (False, "older base")
            elif not roots.base:
                verdict = (False, "older base")
            elif node.key in live_shapes:
                verdict = (True, SHAPE_OF_LIVE_OUTFIT)
            elif node.key in named_bodies:
                verdict = (True, "named by a live outfit model")
            elif isinstance(built_for, str) and built_for and neutral_signature(built_for) in unsure:
                verdict = (True, "shape of its outfit not computable")
            elif isinstance(built_for, str) and built_for and neutral_signature(built_for) in live:
                verdict = (False, STORED_NOT_NEEDED)
            else:
                verdict = (False, "no live outfit on it")
            body_verdicts[node.key] = (*verdict, parents)
        node.reachable, node.reason, parents = body_verdicts[node.key]
        node.parents = dict(parents)
    body_ok = {key: verdict[0] for key, verdict in body_verdicts.items()}
    # 4. Texture store.
    for node in nodes:
        if node.kind != "texture":
            continue
        tsig = node.parents.get("texture_signature")
        built_on = sorted(named_tsigs.get(tsig, set()) - current_tsigs.get(tsig, set()))
        if built_on:
            node.parents["built_on"] = built_on
        bases = {(_json(p).get("base_signature")) for p in node.files if p.suffix.lower() == ".json"}
        bases.discard(None)
        bases.discard("")
        if roots.base is not None and any(b != roots.base for b in bases):
            if roots.head_bases is None:
                node.reachable, node.reason = True, "base unknown"
                continue
            allowed = ({roots.base} if roots.base else set()) | roots.head_bases
            if bases <= allowed:
                node.reachable, node.reason = False, STORED_NOT_NEEDED
                continue
            # Judged first: an older base's texture body goes even from an automatic collect (Ruling 5a
            # keeps only what is merely not predicted now).
            node.reachable, node.reason = False, "older base"
            continue
        if tsig not in live_tsigs:
            node.reachable, node.reason = False, (OUTDATED_TEXTURE if built_on else "no live outfit names it")
            continue
        node.parents["outfits"] = sorted(current_tsigs[tsig])
        node.reachable, node.reason = True, CURRENT_TEXTURE
    # 5. Garments, their fits per body, HairDeck jobs.
    garment_ok: Dict[str, bool] = {}
    stored_garments: Set[str] = set()
    for node in nodes:
        if node.kind != "garment":
            continue
        if roots.garment_keep is None:
            node.reachable, node.reason = True, "garment roots unknown"
        elif node.key in roots.garment_keep:
            node.reachable, node.reason = True, "kept fit"
        elif node.parents.get("item_id") in roots.left_items:
            node.reachable, node.reason = False, STORED_NOT_NEEDED
            stored_garments.add(node.key)
        elif roots.head_garment_keep is None:
            node.reachable, node.reason = True, "garment roots unknown"
        elif node.key in roots.head_garment_keep:
            node.reachable, node.reason = False, STORED_NOT_NEEDED
            stored_garments.add(node.key)
        else:
            node.reachable, node.reason = False, "no owned garment uses this fingerprint"
        garment_ok[node.key] = node.reachable
    # A layered fit lives with its garment group — and dies with an inner piece (boots spec § 12).
    from app.models.inventory import get_item
    for node in nodes:
        if node.kind != "layer":
            continue
        gkey = node.parents["garment"]
        g_ok = True if roots.garment_keep is None else garment_ok.get(
            gkey, gkey in roots.garment_keep or roots.head_garment_keep is None)
        g_stored = not g_ok and (gkey in stored_garments or node.parents.get("item_id") in roots.left_items
                                 or gkey in (roots.head_garment_keep or set()))
        gone = [i for i in (node.parents.get("inner") or []) if get_item(i) is None]
        if gone and (g_ok or g_stored):
            node.reachable, node.reason = False, f"layered over a deleted piece ({', '.join(gone)})"
        elif g_stored:
            node.reachable, node.reason = False, STORED_NOT_NEEDED
        elif not g_ok:
            node.reachable, node.reason = False, "garment fingerprint gone"
        else:
            node.reachable, node.reason = True, "layered fit of a kept garment"
    for node in nodes:
        if node.kind != "body_fit":
            continue
        body = node.parents["body_id"]
        gkey = node.parents["garment"]
        g_ok = True if roots.garment_keep is None else (garment_ok.get(gkey, False) or gkey in roots.garment_keep)
        b_ok = body_ok.get(body, False)
        node.reachable = g_ok and b_ok
        node.reason = ("fit of a kept garment on a live body" if node.reachable
                       else "body gone" if not b_ok
                       else STORED_NOT_NEEDED if gkey in stored_garments
                       or node.parents.get("item_id") in roots.left_items else "garment fingerprint gone")
    from app.core import garment_store
    kept_hsigs: Dict[str, Set[str]] = {}
    stored_hsigs: Dict[str, Set[str]] = {}
    for node in nodes:
        if node.kind != "garment" or (not node.reachable and node.reason != STORED_NOT_NEEDED):
            continue
        target_hsigs = kept_hsigs if node.reachable else stored_hsigs
        for p in node.files:
            if p.suffix == ".json" and p.parent.name == "garments" and not garment_store.is_strands_sidecar(p):
                inputs = _json(p).get("inputs")
                # A HairDeck fit names its job by ``hsig``, a HAAR fit its strand folder by ``ssig``.
                for key in ("hsig", "ssig"):
                    if isinstance(inputs, dict) and inputs.get(key):
                        target_hsigs.setdefault(node.parents["item_id"], set()).add(str(inputs[key]))
    current_hsig: Dict[str, Tuple[str, str]] = {}
    for node in nodes:
        if node.kind != "hairdeck":
            continue
        item, hsig = node.parents["item_id"], node.parents["hsig"]
        if item in roots.hair_items and item not in current_hsig:
            current_hsig[item] = (_hair_hsig(character_name, item), _hair_ssig(character_name, item))
        current = current_hsig.get(item, ("", ""))
        if roots.garment_keep is None:
            node.reachable, node.reason = True, "garment roots unknown"
        elif item not in roots.garment_items:
            node.reachable, node.reason = False, "item not owned"
        elif "" in current or hsig in current:
            node.reachable, node.reason = True, "current HairDeck / HAAR job"
        elif hsig in kept_hsigs.get(item, set()):
            node.reachable, node.reason = True, "job of a kept fit"
        elif roots.head_garment_keep is None:
            node.reachable, node.reason = True, "garment roots unknown"
        elif hsig in stored_hsigs.get(item, set()):
            node.reachable, node.reason = False, STORED_NOT_NEEDED
        else:
            node.reachable, node.reason = False, "older HairDeck job"
    # 6. Temp work folders.
    from app.core.timeutils import utc_now
    try:
        from app.core import model3d
        active = set(model3d.active_stages())
    except Exception:
        active = set()
    now = utc_now().timestamp()
    for node in nodes:
        if node.kind != "temp":
            continue
        target = node.dirs[0] if node.dirs else (node.files[0] if node.files else None)
        if target is not None and str(target.resolve()) in active:
            node.reachable, node.reason = True, "live stage"
        elif now - node.newest_mtime() < TEMP_GRACE_S:
            node.reachable, node.reason = True, "recent work folder"
        else:
            node.reachable, node.reason = False, "left behind by an ended run"
    for node in nodes:
        if node.kind == "face_view":
            node.reachable, node.reason = True, "profile picture"


def _protect(nodes: List[Node], roots: Roots, *, explicit: bool, automatic: bool = False) -> None:
    """Mark unreachable nodes that must not go now (``protected``).
    ``automatic`` (hooks, sweep): what is stored but not needed now stays
    (``STORED``, module docstring MODE)."""
    from app.core.timeutils import utc_now
    now = utc_now().timestamp()
    stored_bodies = {n.key for n in nodes if n.kind == "body" and n.reason == STORED_NOT_NEEDED}
    for node in nodes:
        if node.reachable:
            continue
        item = node.parents.get("item_id")
        if node.kind in ("outfit", "base", "body") and (node.key in roots.running_sigs
                                                        or (roots.worn and node.key == roots.worn)):
            node.protected = "running"
        elif node.kind == "body_fit" and node.parents.get("body_id") in roots.running_sigs:
            node.protected = "running"
        elif item and item in roots.running_items:
            node.protected = "running"
        elif automatic and (node.reason in (STORED_NOT_NEEDED, OUTDATED_TEXTURE)
                            or (node.kind == "body_fit" and node.reason == "body gone"
                                and node.parents.get("body_id") in stored_bodies)):
            node.protected = STORED
        elif not explicit and node.kind != "temp" and now - node.newest_mtime() < GRACE_S:
            node.protected = "grace"


def analyse(character_name: str, *, roots: Optional[Roots] = None, explicit: bool = True,
            deadline: Optional[float] = None, automatic: bool = False) -> Analysis:
    """The judged graph of a character (read-only). ``deadline``
    (``time.monotonic()``): raises ``GcOverBudget`` once it passes.
    ``automatic``: ``_protect``'s stored rule."""
    from app.core import body_shape
    nodes, unknown = scan(character_name)
    _check_deadline(deadline, character_name)
    roots = roots if roots is not None else compute_roots(character_name)
    _check_deadline(deadline, character_name)
    with body_shape.forced(body_shape.PICTURE):
        _judge(character_name, nodes, roots, deadline)
    if roots.sliders is not None:
        first = [(node.reachable, node.reason, dict(node.parents)) for node in nodes]
        with body_shape.forced(body_shape.SLIDERS):
            _judge(character_name, nodes, roots.sliders, deadline)
        for node, (reachable, reason, parents) in zip(nodes, first):
            if reachable or not node.reachable:   # the picture way's verdict, unless only the slider way needs it
                node.reachable, node.reason, node.parents = reachable, reason, parents
    _protect(nodes, roots, explicit=explicit, automatic=automatic)
    return Analysis(character_name, roots, nodes, unknown)


# --- Deletion -------------------------------------------------------------------

def _try_lock(namespace: str, key: str):
    """The keyed lock when no OTHER thread holds it (acquired), else None."""
    from app.core.keyed_lock import keyed_lock
    lock = keyed_lock(namespace, key)
    return lock if lock.acquire(blocking=False) else None


def _remove(paths: Iterable[Path], allowed_root: Path) -> Tuple[int, int]:
    """Unlink files inside ``allowed_root``; ``(files, bytes)`` removed."""
    count = freed = 0
    base = allowed_root.resolve()
    for p in paths:
        try:
            if not p.resolve().is_relative_to(base) or p.resolve() == base:
                logger.warning("Artefact GC: %s outside %s, not removed", p, allowed_root)
                continue
            size = p.lstat().st_size
            p.unlink()
            count += 1
            freed += size
        except FileNotFoundError:
            continue
        except OSError as e:
            logger.warning("Artefact GC: %s not removed: %s", p, e)
    return count, freed


def _prune_empty(folder: Path, stop: Path) -> None:
    """Remove ``folder`` and its empty sub-folders, then empty parents up to
    (not including) ``stop``."""
    if not folder.is_dir() or folder.is_symlink():
        return
    for sub in sorted((p for p in folder.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            sub.rmdir()
        except OSError:
            pass
    current = folder
    while current != stop and current.is_relative_to(stop):
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _delete_node(character_name: str, node: Node, root: Path) -> Tuple[int, int, str]:
    """Delete one node under the locks its kind needs; ``(files, bytes,
    skip reason)``."""
    from app.core.keyed_lock import keyed_lock
    if node.kind in ("outfit", "base", "body"):
        held = []
        if node.kind == "body":
            lock = _try_lock("outfit_body", f"{character_name}:{node.key}")
            if lock is None:
                return 0, 0, "running"
            held.append(lock)
        try:
            from app.core import model3d
            directory = root / "model3d"
            with keyed_lock("model3d", f"{character_name}:{node.key}"), \
                    keyed_lock("model3d_publication", str(directory)):
                if any(sig == node.key and name == character_name
                       for name, sig in model3d.active_stages().values()):
                    return 0, 0, "running"
                count, freed = _remove(node.files, root)
                for folder in node.dirs:
                    _prune_empty(folder, directory / "rollback")
                key = (str(directory), node.key)
                model3d._publication_epochs[key] = model3d._publication_epochs.get(key, 0) + 1
            return count, freed, ""
        finally:
            for lock in held:
                lock.release()
    if node.kind in ("garment", "layer", "body_fit", "hairdeck"):
        from app.core import garment_store
        garments_root = garment_store._root(character_name)
        held = []
        if node.kind == "body_fit":
            lock = _try_lock("garment_body_fit", f"{character_name}:{node.parents['body_id']}")
            if lock is None:
                return 0, 0, "running"
            held.append(lock)
        try:
            count, freed = _remove(node.files, garments_root)
            # A folder (a body's fits, a HairDeck job) goes only once it is empty.
            for folder in node.dirs:
                _prune_empty(folder, folder.parent)
            if node.kind == "body_fit":
                _prune_empty(garments_root / garment_store.BODIES_DIR, garments_root)
            return count, freed, ""
        finally:
            for lock in held:
                lock.release()
    if node.kind == "texture":
        return (*_remove(node.files, root), "")
    if node.kind == "temp":
        target = node.dirs[0] if node.dirs else (node.files[0] if node.files else None)
        if target is None:
            return 0, 0, ""
        size = node.size()
        count = len(node.files)
        try:
            if not target.resolve().is_relative_to(root.resolve()):
                return 0, 0, "outside"
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        except FileNotFoundError:
            return 0, 0, ""
        except OSError as e:
            logger.warning("Artefact GC %s: %s not removed: %s", character_name, target, e)
            return 0, 0, "error"
        return count, size, ""
    return 0, 0, "not deletable"


def _descendants(nodes: List[Node], keys: Set[str]) -> Set[str]:
    """``keys`` plus the body fits hanging from a wanted garment or body key."""
    out = set(keys)
    for node in nodes:
        if node.kind == "body_fit" and (node.parents.get("garment") in keys or node.parents.get("body_id") in keys):
            out.add(node.key)
        elif node.kind == "layer" and node.parents.get("garment") in keys:
            out.add(node.key)
    return out


def _entry(node: Node) -> Dict[str, Any]:
    return {"key": node.key, "kind": node.kind, "category": node.category, "files": len(node.files),
            "bytes": node.size(), "reason": node.reason, "protected": node.protected,
            "parents": {k: v for k, v in node.parents.items() if v}}


def collect(character_name: str, *, dry_run: bool = False, explicit: bool = False,
            keys: Optional[Iterable[str]] = None, reason: str = "",
            roots: Optional[Roots] = None, budget_s: Optional[float] = None,
            automatic: bool = False) -> Dict[str, Any]:
    """Delete every unreachable node of the character (``keys``: only those
    and the body fits hanging from them) — or, with ``dry_run``, only list
    them. ``explicit`` (a delete path, a click) skips the grace window; what
    is running is never deleted. ``automatic`` (``collect_quietly``: hooks,
    sweep) keeps what is stored but not needed now (module docstring MODE,
    Ruling 5a) — only a collect a person asked for deletes it. Returns ``{character, reason, dry_run,
    explicit, orphans: [...], deleted_files, freed_bytes, skipped: [...],
    unknown: [...], totals: {category: {total, reachable, orphans, bytes}},
    seconds, aborted}``. ``budget_s``: a judgement that runs past it is
    abandoned and NOTHING is deleted (``aborted`` names why) — an automatic
    caller must never hang on a pathological wardrobe. The same when the
    work in progress cannot be read (``running_state``: ``aborted`` =
    ``RUNNING_UNKNOWN`` + the registries), dry run or not. Never mints a
    directory for a vanished character."""
    report: Dict[str, Any] = {"character": character_name, "reason": reason, "dry_run": dry_run,
                              "explicit": explicit, "orphans": [], "deleted_files": 0, "freed_bytes": 0,
                              "skipped": [], "unknown": [], "totals": {}, "seconds": 0.0, "aborted": ""}
    root = _char_dir(character_name)
    if not root.is_dir():
        return report
    started = time.monotonic()
    try:
        analysis = analyse(character_name, roots=roots, explicit=explicit,
                           deadline=started + budget_s if budget_s is not None else None, automatic=automatic)
    except GcOverBudget as exc:
        report["aborted"] = str(exc)
        report["seconds"] = round(time.monotonic() - started, 2)
        logger.warning("Artefact GC %s (%s): abandoned after %.1f s (budget %.0f s) — nothing deleted",
                       character_name, reason or "manual", report["seconds"], budget_s)
        return report
    if analysis.roots.running_unknown:
        # A run that is not in the (incomplete) running set may be writing a node judged an orphan: this pass
        # deletes nothing, and says so like an over-budget pass (the improvement keeps its step pending).
        report["aborted"] = analysis.roots.running_unknown
        report["seconds"] = round(time.monotonic() - started, 2)
        logger.warning("Artefact GC %s (%s): %s", character_name, reason or "manual", report["aborted"])
        return report
    wanted = _descendants(analysis.nodes, set(keys)) if keys is not None else None
    for category in CATEGORIES:
        group = [n for n in analysis.nodes if n.category == category]
        orphans = [n for n in group if not n.reachable]
        report["totals"][category] = {"total": len(group), "reachable": len(group) - len(orphans),
                                      "orphans": len(orphans), "bytes": sum(n.size() for n in orphans)}
    report["unknown"] = [p.relative_to(root).as_posix() for p in analysis.unknown]
    deleted = freed = 0
    for node in analysis.nodes:
        if node.reachable or (wanted is not None and node.key not in wanted):
            continue
        entry = _entry(node)
        report["orphans"].append(entry)
        if node.protected:
            report["skipped"].append({"key": node.key, "why": node.protected})
            continue
        if dry_run:
            continue
        count, size, skip = _delete_node(character_name, node, root)
        deleted += count
        freed += size
        if skip:
            report["skipped"].append({"key": node.key, "why": skip})
    report["deleted_files"], report["freed_bytes"] = deleted, freed
    report["seconds"] = round(time.monotonic() - started, 2)
    logger.info("Artefact GC %s (%s%s%s): %d orphan node(s), %d file(s) %s, %.1f MB, %d skipped, "
                "%d unknown, %.1f s",
                character_name, reason or "manual", ", explicit" if explicit else "", ", dry run" if dry_run else "",
                len(report["orphans"]), deleted if not dry_run else sum(e["files"] for e in report["orphans"]),
                "deleted" if not dry_run else "would go",
                (freed if not dry_run else sum(e["bytes"] for e in report["orphans"])) / 1e6,
                len(report["skipped"]), len(report["unknown"]), report["seconds"])
    return report


def body_chain(nodes: List[Node], root: Path, body_id: str) -> Set[str]:
    """The keys of an outfit body's chain among ``nodes``: the body itself
    (refs + meshes), its body fits (``_descendants``: layers and failures
    included) and every outfit model built ON it — a copy of the body whose
    sidecar names it as ``body_id``, with its garment assembly (made of the
    body's fits) and its capsule set (sidecar)."""
    keys = _descendants(nodes, {body_id})
    for node in nodes:
        if node.kind == "outfit" and node.category == "meshes" \
                and _json(root / "model3d" / f"{node.key}.json").get("body_id") == body_id:
            keys.add(node.key)
    return keys


def _body_delete_nodes(character_name: str, root: Path, body_id: str) -> List[Tuple[Node, bool]]:
    """What ``delete_body`` takes for ``body_id``: ``[(node, running)]`` over the body's chain
    (``body_chain``) — the body, its body fits and the outfit MODELS on it (an outfit's refs are its dressed
    views, the texture's source, and stay); ``running`` = work in progress protects the node."""
    nodes, _unknown = scan(character_name)
    wanted = body_chain(nodes, root, body_id)
    running, _items, unknown = running_state(character_name)
    out: List[Tuple[Node, bool]] = []
    for node in nodes:
        if node.key not in wanted or node.kind not in ("body", "body_fit", "outfit"):
            continue
        if node.kind == "outfit" and node.category != "meshes":
            continue
        # Work in progress that cannot be read protects every node of the chain.
        out.append((node, bool(unknown) or node.key in running
                    or (node.kind == "body_fit" and node.parents.get("body_id") in running)))
    return out


def delete_body_preview(character_name: str, body_id: str) -> Dict[str, Any]:
    """What ``delete_body`` WOULD delete, read-only (Ruling A64: the confirmation lists it before the click):
    ``{files: [path relative to the character folder], bytes, outfit_models: [signature], running: [key]}``.
    ValueError for an id not shaped like an outfit body; every listed path lies inside the character folder."""
    if not _OUTFIT_BODY_RE.fullmatch(str(body_id or "")):
        raise ValueError(f"not an outfit body id: {str(body_id)[:40]!r}")
    root = _char_dir(character_name)
    out: Dict[str, Any] = {"files": [], "bytes": 0, "outfit_models": [], "running": []}
    if not root.is_dir():
        return out
    resolved = root.resolve()
    for node, running in _body_delete_nodes(character_name, root, body_id):
        if running:
            out["running"].append(node.key)
            continue
        if node.kind == "outfit":
            out["outfit_models"].append(node.key)
        for path in node.files:
            try:
                rel = path.resolve().relative_to(resolved)
                size = path.stat().st_size
            except (OSError, ValueError):
                continue   # outside the character folder or gone: never listed, never deleted (``_remove``)
            out["files"].append(rel.as_posix())
            out["bytes"] += size
    out["files"].sort()
    return out


def texture_files(character_name: str, tsig: str) -> Dict[str, Any]:
    """The files of ONE texture body (its texture node), read-only: ``{files, bytes}`` like
    ``delete_body_preview``; empty when nothing of it is stored. ValueError for a key not shaped like a tsig."""
    from app.core import base_body
    from app.core.outfit_cache_gc import TEXTURE_KEY_PREFIX
    if not base_body.is_texture_signature(tsig):
        raise ValueError(f"not a texture signature: {str(tsig)[:40]!r}")
    root = _char_dir(character_name)
    out: Dict[str, Any] = {"files": [], "bytes": 0, "outfit_models": [], "running": []}
    if not root.is_dir():
        return out
    resolved = root.resolve()
    nodes, _unknown = scan(character_name)
    for node in nodes:
        if node.kind != "texture" or node.key != TEXTURE_KEY_PREFIX + tsig:
            continue
        for path in node.files:
            try:
                rel = path.resolve().relative_to(resolved)
                size = path.stat().st_size
            except (OSError, ValueError):
                continue
            out["files"].append(rel.as_posix())
            out["bytes"] += size
    out["files"].sort()
    return out


def delete_body(character_name: str, body_id: str, *, reason: str = "outfit body deleted") -> Dict[str, Any]:
    """Explicit delete of ONE outfit body and its whole chain (``body_chain``)
    — the Figure tab's Delete (``figure.delete_stored``). Unlike ``collect`` the chain goes
    although a root may still reach it (the user asked for it): the outfit
    models on it are rebuilt on their next build, which meshes the body
    again. The texture (dressed views + texture body) is the body's INPUT,
    shared with the retexture mode, and stays. Only work in progress
    protects a node (``running_keys``, the body and body-fit locks inside
    ``_delete_node``). Returns ``{character, body_id, deleted: [{key, kind,
    category, files, bytes}], deleted_files, freed_bytes, skipped: [{key,
    why}]}``; ValueError for an id not shaped like an outfit body."""
    if not _OUTFIT_BODY_RE.fullmatch(str(body_id or "")):
        raise ValueError(f"not an outfit body id: {str(body_id)[:40]!r}")
    report: Dict[str, Any] = {"character": character_name, "body_id": body_id, "deleted": [],
                              "deleted_files": 0, "freed_bytes": 0, "skipped": []}
    root = _char_dir(character_name)
    if not root.is_dir():
        return report
    started = time.monotonic()
    for node, running in _body_delete_nodes(character_name, root, body_id):
        if running:
            report["skipped"].append({"key": node.key, "why": "running"})
            continue
        entry = _entry(node)
        count, size, skip = _delete_node(character_name, node, root)
        report["deleted_files"] += count
        report["freed_bytes"] += size
        if skip:
            report["skipped"].append({"key": node.key, "why": skip})
        else:
            report["deleted"].append({k: entry[k] for k in ("key", "kind", "category", "files", "bytes")})
    logger.info("Artefact GC %s (%s %s): %d node(s), %d file(s), %.1f MB, %d skipped, %.1f s", character_name,
                reason, body_id, len(report["deleted"]), report["deleted_files"], report["freed_bytes"] / 1e6,
                len(report["skipped"]), time.monotonic() - started)
    return report


def texture_verdicts(character_name: str) -> Dict[str, Node]:
    """``{tsig: judged texture node}`` of the texture bodies: the walk of
    ``collect`` (explicit) WITHOUT the reachable-set enumeration — an outfit
    entry without a manifest is kept ("producibility undetermined"), so a
    texture shown deletable here is deletable by ``collect`` too. Read-only,
    bounded by ``HOOK_BUDGET_S`` (``GcOverBudget``)."""
    from app.core.outfit_cache_gc import TEXTURE_KEY_PREFIX
    roots = compute_roots(character_name)

    def not_enumerated() -> Set[str]:
        raise ValueError("not enumerated for display")
    for way in (roots, roots.sliders):
        if way is not None:
            way.reachable = not_enumerated
    analysis = analyse(character_name, roots=roots, explicit=True, deadline=time.monotonic() + HOOK_BUDGET_S)
    return {n.key[len(TEXTURE_KEY_PREFIX):]: n for n in analysis.nodes if n.kind == "texture"}


def delete_texture(character_name: str, tsig: str, *, reason: str = "texture body deleted") -> Dict[str, Any]:
    """Explicit delete of ONE texture body (its texture node: the dressed
    views of the store + the texture GLB) through ``collect`` (explicit,
    ``keys``) — only while no root reaches it. Returns the collect report;
    ``LookupError`` when there is no such texture, ``TextureNeeded`` (a
    LookupError) when a live outfit would be built on it now (its reason and
    outfits attached). ValueError for a key not shaped like a tsig."""
    from app.core import base_body
    from app.core.outfit_cache_gc import TEXTURE_KEY_PREFIX
    if not base_body.is_texture_signature(tsig):
        raise ValueError(f"not a texture signature: {str(tsig)[:40]!r}")
    key = TEXTURE_KEY_PREFIX + tsig
    roots = compute_roots(character_name)
    analysis = analyse(character_name, roots=roots, explicit=True)
    node = next((n for n in analysis.nodes if n.kind == "texture" and n.key == key), None)
    if node is None:
        raise LookupError(f"no texture body {tsig}")
    if node.reachable:
        raise TextureNeeded(node)
    report = collect(character_name, explicit=True, keys=[key], reason=reason, roots=roots)
    if key not in {entry["key"] for entry in report["orphans"]}:
        # Became current between the two walks (an outfit build): nothing was deleted.
        raise TextureNeeded(node)
    return report


class TextureNeeded(LookupError):
    """``delete_texture``: a live outfit would be built on the texture now."""

    def __init__(self, node: Node):
        super().__init__(f"{node.key}: {node.reason}")
        self.node = node


def collect_quietly(character_name: str, reason: str, *, explicit: bool = True) -> Optional[Dict[str, Any]]:
    """``collect`` for a delete path and the daily sweep: never raises (a
    failed sweep must not fail the delete that asked for it), gives up
    after ``HOOK_BUDGET_S`` without deleting anything, and is AUTOMATIC:
    what is stored but not needed now stays (``STORED``, Ruling 5a)."""
    try:
        return collect(character_name, explicit=explicit, reason=reason, budget_s=HOOK_BUDGET_S, automatic=True)
    except Exception:
        logger.exception("Artefact GC %s after %s failed", character_name, reason)
        return None


def item_holders(item_id: str) -> List[str]:
    """Characters with an inventory entry of ``item_id`` or garment files of
    it — asked BEFORE an item is deleted (its inventory rows go with it)."""
    from app.core import garment_store
    from app.models.character import list_available_characters
    from app.models.inventory import get_character_inventory
    out: List[str] = []
    for name in list_available_characters():
        try:
            entries = (get_character_inventory(name) or {}).get("inventory") or []
        except Exception:
            entries = []
        if any(e.get("item_id") == item_id for e in entries) or any(
                key[0] == item_id for key in garment_store.stored_groups(name)):
            out.append(name)
    return out


#: The node kinds that hold a garment item's own files (``scan``): its fingerprint groups, its layered fits, its
#: fits on outfit bodies and its HairDeck / HAAR job folders.
ITEM_NODE_KINDS = ("garment", "layer", "body_fit", "hairdeck")


def _files_under(path: Path) -> List[Path]:
    if path.is_dir() and not path.is_symlink():
        return [p for p in path.rglob("*") if p.is_file() and not p.is_symlink()]
    return [path] if path.is_file() and not path.is_symlink() else []


def _rebuild_estimate(character_name: str, item: Dict[str, Any], kind: str,
                      nodes: List[Node]) -> Tuple[Optional[int], str]:
    """``(hub jobs, note)`` of making the piece's own mesh again for the character from its first step
    (``garments.run_estimate`` forced from the first step of its chain — every image, the mesh, the fit). A
    closable clothing piece counts each state whose current fingerprint group is among ``nodes`` (the worn state
    when none is). ``(None, why)`` when it cannot be estimated."""
    from app.core import garment_set, garments, garment_store as gs
    item_id = str(item.get("id") or "")
    states: List[Optional[str]] = [None]
    if kind == garment_set.CLOTHING and garment_set.closable_of(item):
        fsigs = {str(n.parents.get("fsig") or "") for n in nodes}
        found: List[Optional[str]] = []
        for state in ("closed", "open"):
            try:
                if gs.garment_fsig(character_name, item_id, state=state) in fsigs:
                    found.append(state)
            except ValueError:
                continue
        states = found or [None]
    try:
        first = gs.steps_for(kind, gs.kind_method(kind, character_name, {}, item_id=item_id))[0]
    except (ValueError, IndexError) as exc:
        return None, str(exc)
    total, notes = 0, []
    for state in states:
        est = garments.run_estimate(character_name, item_id, state=state, from_step=first)
        if est.get("hub_jobs") is None:
            return None, str(est.get("note") or "cost unknown")
        total += int(est["hub_jobs"])
        notes.append(str(est.get("note") or "") + (f" ({state})" if state and len(states) > 1 else ""))
    return total, " · ".join(n for n in notes if n)


def own_mesh_files(item_id: str) -> Dict[str, Any]:
    """What a cleanup a person asks for takes once an own-mesh outfit piece was switched to ``in_body`` /
    ``accessory`` (Ruling A63) — read-only, deletes nothing.

    Off own mesh the item is no own-mesh kind (``garment_set.garment_kind_of`` → None), so
    ``outfit_cache_gc._garment_roots`` keeps nothing of it: its nodes are ``STORED_NOT_NEEDED`` (the automatic
    collects leave them). Counted here is what is KEPT now and would go then — per character with garment files of it
    (``item_holders``), the nodes of this item (``ITEM_NODE_KINDS``) that THIS module's judgement (``analyse``)
    calls reachable today: the current fingerprint group (images, prepared mesh, fit, ``low/``, ``failed/``,
    attempts), the served and the newest accepted fits, the layered fits and the fits on live outfit bodies. What
    is unreachable now is not counted. A judgement that cannot
    be computed counts every node of the item (an upper bound — a warning never understates). FOOTWEAR also has the
    world shoe source ``<world>/footwear/<item>/`` (``footwear_source.collect``): the files its dry run keeps now.

    ``{item_id, mode, kind, files, bytes, hub_jobs, note, characters: [{name, files, bytes, hub_jobs, note}],
    world: {files, bytes}}`` — ``hub_jobs`` what making it again costs (``_rebuild_estimate``): clothing the sum
    over the characters (each makes its own chain), footwear the largest one (the shoe source is made once per
    item, the fit is CPU work); None with ``note`` when one cannot be estimated. A piece that is not an own mesh
    now has nothing kept as one: zeros (switching between two modes without an own mesh drops no own-mesh file). LookupError
    for an unknown item."""
    from app.core import footwear_source, garment_set
    from app.models.inventory import get_item
    item = get_item(item_id)
    if item is None:
        raise LookupError(f"Item {str(item_id)[:80]!r} not found")
    kind = garment_set.garment_kind_of(item)
    out: Dict[str, Any] = {"item_id": item_id, "mode": garment_set.mesh_mode_of(item) or "", "kind": kind or "",
                           "files": 0, "bytes": 0, "hub_jobs": 0, "note": "", "characters": [],
                           "world": {"files": 0, "bytes": 0}}
    if kind not in garment_set.OWN_MESH_PIECE_KINDS:
        return out
    unknown: List[str] = []
    jobs: List[int] = []
    for name in item_holders(item_id):
        try:
            analysis = analyse(name, explicit=True, deadline=time.monotonic() + HOOK_BUDGET_S)
            nodes = [n for n in analysis.nodes if n.kind in ITEM_NODE_KINDS
                     and n.parents.get("item_id") == item_id and n.reachable]
        except Exception:  # noqa: BLE001 — count every node of the item rather than none
            logger.exception("Own-mesh files of %s: judgement of %s failed — counting every file", item_id, name)
            nodes = [n for n in scan(name)[0] if n.kind in ITEM_NODE_KINDS and n.parents.get("item_id") == item_id]
        files = [p for n in nodes for p in n.files]
        if not files:
            continue
        size = sum(n.size() for n in nodes)
        hub, note = _rebuild_estimate(name, item, kind, nodes)
        out["characters"].append({"name": name, "files": len(files), "bytes": size, "hub_jobs": hub, "note": note})
        if hub is None:
            unknown.append(f"{name}: {note}")
        else:
            jobs.append(hub)
    if kind == garment_set.FOOTWEAR:
        try:
            folder = footwear_source.item_dir(item_id)
            report = footwear_source.collect(dry_run=True)
            gone = {p for path in report["removed"] for p in _files_under(Path(path))}
            kept = [p for p in _files_under(folder) if p not in gone]
            out["world"] = {"files": len(kept), "bytes": sum(p.stat().st_size for p in kept)}
        except (OSError, ValueError):
            logger.exception("Own-mesh files of %s: shoe source unreadable", item_id)
        if out["world"]["files"] and not out["characters"]:
            # Only the shoe source is stored: its chain is estimated through any character holding the piece.
            holders = [n for n in item_holders(item_id) if garment_set.holds(n, item_id)]
            hub, note = _rebuild_estimate(holders[0], item, kind, []) if holders else (None, "nobody holds it")
            if hub is None:
                unknown.append(note)
            else:
                jobs.append(hub)
    out["files"] = sum(c["files"] for c in out["characters"]) + out["world"]["files"]
    out["bytes"] = sum(c["bytes"] for c in out["characters"]) + out["world"]["bytes"]
    if unknown:
        out["hub_jobs"], out["note"] = None, "; ".join(unknown)
    else:
        out["hub_jobs"] = (max(jobs) if kind == garment_set.FOOTWEAR else sum(jobs)) if jobs else 0
        out["note"] = " · ".join(f"{c['name']}: {c['note']}" for c in out["characters"] if c["note"])
    return out


def sweep_all() -> Dict[str, int]:
    """The daily sweep: ``collect`` (grace on) for every character with
    derived files. ``{characters, deleted_files, freed_bytes}``."""
    from app.models.character import list_available_characters
    totals = {"characters": 0, "deleted_files": 0, "freed_bytes": 0}
    for name in list_available_characters():
        try:
            root = _char_dir(name)
        except ValueError:
            continue
        if not any((root / d).is_dir() for d in ROOT_DIRS):
            continue
        result = collect_quietly(name, "daily sweep", explicit=False)
        if result:
            totals["characters"] += 1
            totals["deleted_files"] += result["deleted_files"]
            totals["freed_bytes"] += result["freed_bytes"]
    if totals["deleted_files"]:
        logger.info("Artefact GC daily sweep: %d file(s), %.1f MB over %d character(s)",
                    totals["deleted_files"], totals["freed_bytes"] / 1e6, totals["characters"])
    try:
        # The world shoe sources hang on the items and the kept footwear fits (footwear_source.collect).
        from app.core import footwear_source
        shoes = footwear_source.collect()
        totals["deleted_files"] += shoes["deleted_files"]
        totals["freed_bytes"] += shoes["freed_bytes"]
    except Exception:  # noqa: BLE001 — the sweep's own result stands
        logger.exception("Footwear source GC failed")
    return totals
