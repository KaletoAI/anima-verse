"""Expression-set metadata and atomic Shared/World editing.

Expression groups are not pose place types. One immutable effective snapshot
is shared by mood matching, rendering and maintenance.
"""
from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
import json
import threading
from types import MappingProxyType
from typing import Mapping
from app.core.pose_catalog_edit import CatalogEditError

from app.core import embedding, pose_catalog
from app.core.embedding import SingleFlight

SHIPPED_SETS = frozenset({"humanoid", "animal"})
#: ``_store`` of an entry an active package brings (no store holds it; an edit of it makes the world's own version)
PACKAGE_STORE = "package"

class ExpressionSetError(CatalogEditError, ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(status=status, detail=message)

    def __str__(self):
        return self.detail


@dataclass(frozen=True)
class ExpressionSet:
    id: str
    label: str
    default: str
    lora: str              # one LoRA for every render of this set ("" = none)
    lora_strength: float
    members: tuple[str, ...]
    store: str


@dataclass(frozen=True)
class ExpressionCatalog:
    revision: str
    sets: Mapping[str, ExpressionSet]
    entries: Mapping[str, Mapping]


def _documents():
    shared = deepcopy(pose_catalog._read_shared("expression"))
    world = {"entries": pose_catalog.world_entries("expression"),
             "groups": pose_catalog._world_rows("expression", "group")}
    for doc in (shared, world):
        doc.setdefault("entries", {})
        doc.setdefault("groups", {})
    return shared, world


def _strength(value) -> float:
    try:
        return round(float(value), 2) if value not in (None, "") else 1.0
    except (TypeError, ValueError):
        return 1.0


def _package_documents():
    """What the active packages add to the catalog, in id order: ``[{"entries": {key: {set, label, prompt, synonyms}},
    "synonyms": {key: [alias]}}]`` (manifest key ``expressions``, checked by the loader)."""
    from app.plugins.registry import packages
    return [package.expressions for package in packages() if package.expressions]


def _with_packages(entries, groups, documents):
    """Lay the packages' expressions below both stores: nothing of them is ever written into one. An entry is offered
    where no store has its key and its set exists; synonyms go to an entry of the shared catalog — a world that keeps
    its own version of it decides alone."""
    def taken(set_id):
        """Every word the set answers to already: a package never makes one ambiguous."""
        return {alias for member in groups[set_id].members if member in entries
                for alias in (member, *entries[member]["synonyms"])}

    for document in documents:
        for key, entry in document["entries"].items():
            set_id = entry["set"]
            if set_id not in groups:
                continue
            if key not in entries:
                words = taken(set_id)
                if key in words:
                    continue
                entries[key] = MappingProxyType({
                    "prompt": entry["prompt"], "label": entry["label"], "_store": PACKAGE_STORE,
                    "synonyms": tuple(alias for alias in entry["synonyms"] if alias not in words)})
            if not any(key in spec.members for spec in groups.values()):
                groups[set_id] = replace(groups[set_id], members=(*groups[set_id].members, key))
        for key, synonyms in document["synonyms"].items():
            entry = entries.get(key)
            set_id = next((sid for sid, spec in groups.items() if key in spec.members), "")
            if entry is None or entry["_store"] != "shared" or not set_id:
                continue
            words = taken(set_id)
            entries[key] = MappingProxyType({**entry, "synonyms": (
                *entry["synonyms"], *(alias for alias in synonyms if alias not in words))})


def _without_gone_members(spec, entries):
    """A world's version of a set may name an expression that no longer exists anywhere (its package left): the set
    works without it. The stored document stays as it is, so the member is back with its package."""
    members = tuple(key for key in spec.members if key in entries)
    if members == spec.members or not members:
        return spec
    return replace(spec, members=members, default=spec.default if spec.default in members else members[0])


def _snapshot(shared, world) -> ExpressionCatalog:
    packages = _package_documents()
    entries = {}
    groups = {}
    for store, doc in (("shared", shared), ("world", world)):
        for key, entry in doc["entries"].items():
            entries[key] = MappingProxyType({
                "prompt": str(entry.get("prompt") or "").strip(),
                "label": str(entry.get("label") or key.replace("_", " ").title()),
                "synonyms": tuple(str(s).strip().lower() for s in entry.get("synonyms", [])),
                "_store": store,
            })
        for key, group in doc["groups"].items():
            groups[key] = ExpressionSet(
                key, str(group.get("label") or key), str(group.get("default") or ""),
                str(group.get("lora") or "").strip(), _strength(group.get("lora_strength")),
                tuple(group.get("members") or ()), store)
    _with_packages(entries, groups, packages)
    groups = {key: _without_gone_members(spec, entries) if spec.store == "world" else spec
              for key, spec in groups.items()}
    raw = json.dumps([shared, world, *([packages] if packages else [])], sort_keys=True, ensure_ascii=False)
    return ExpressionCatalog(hashlib.sha256(raw.encode()).hexdigest(),
                             MappingProxyType(groups), MappingProxyType(entries))


def catalog_snapshot() -> ExpressionCatalog:
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("pose_catalog", "expression"):
        result = _snapshot(*_documents())
        problems = validate_expression_catalog(result)
        if problems:
            raise ExpressionSetError("; ".join(problems), 409)
        return result


def validate_expression_catalog(catalog: ExpressionCatalog, *, legacy_shared_keys=()) -> list[str]:
    problems = []
    owners = {}
    for sid, spec in catalog.sets.items():
        if not spec.members:
            problems.append(f"Expression set '{sid}' needs members")
        if spec.default not in spec.members:
            problems.append(f"Expression set '{sid}' default is not a member")
        aliases = {}
        for key in spec.members:
            if key in owners:
                problems.append(f"Expression '{key}' belongs to multiple sets")
            owners[key] = sid
            entry = catalog.entries.get(key)
            if entry is None:
                problems.append(f"Expression set '{sid}' references missing '{key}'")
                continue
            if not entry["prompt"]:
                problems.append(f"Expression '{key}' needs a prompt")
            for alias in (key, *entry["synonyms"]):
                if alias in aliases and aliases[alias] != key:
                    problems.append(f"Alias '{alias}' is ambiguous in set '{sid}'")
                aliases[alias] = key
    for key in catalog.entries:
        if key not in owners and key not in legacy_shared_keys:
            problems.append(f"Expression '{key}' has no set")
    for sid in SHIPPED_SETS:
        if sid not in catalog.sets:
            problems.append(f"Shipped expression set '{sid}' is missing")
    return problems


def set_for_character(name: str, *, profile=None, catalog=None) -> ExpressionSet:
    from app.models.character import get_character_profile
    from app.models.character_template import is_feature_enabled
    profile = get_character_profile(name) if profile is None else profile
    catalog = catalog_snapshot() if catalog is None else catalog
    selected = str((profile or {}).get("expression_set") or "").strip()
    if not selected:
        from app.models.character_template import get_template
        template = get_template((profile or {}).get("template") or "") if profile else None
        humanoid = (template.get("features", {}).get("humanoid", True) if template
                    else is_feature_enabled(name, "humanoid"))
        selected = "humanoid" if humanoid else "animal"
    if selected not in catalog.sets:
        raise ExpressionSetError(f"Unknown expression set '{selected}'; choose a valid set in character settings", 409)
    return catalog.sets[selected]


def sets_payload(catalog=None):
    from dataclasses import asdict
    cat = catalog_snapshot() if catalog is None else catalog
    return {key: asdict(spec) for key, spec in cat.sets.items()}


def _write_world(conn, kind, documents):
    from app.core.timeutils import utc_now_iso
    conn.execute("DELETE FROM pose_catalog_world WHERE axis='expression' AND kind=?", (kind,))
    for key, doc in documents.items():
        conn.execute("INSERT INTO pose_catalog_world(axis,kind,key,doc,updated_at) VALUES('expression',?,?,?,?)",
                     (kind, key, json.dumps(doc, ensure_ascii=False), utc_now_iso()))


def _edit(change):
    from app.core.pose_catalog_edit import catalog_txn, after_write
    from app.core.db import transaction
    with catalog_txn("expression"):
        shared, world = _documents()
        original = deepcopy(shared)
        shared_written = False
        try:
            with transaction() as conn:
                result = change(shared, world, conn)
                marker = conn.execute("SELECT value FROM schema_meta WHERE key='expression_sets_v1'").fetchone()
                legacy_shared = json.loads(marker[0]) if marker else []
                problems = validate_expression_catalog(
                    _snapshot(shared, {"entries": {}, "groups": {}}), legacy_shared_keys=legacy_shared)
                problems += validate_expression_catalog(_snapshot(shared, world))
                if problems:
                    raise ExpressionSetError("; ".join(problems))
                if shared != original:
                    pose_catalog.write_shared_document("expression", shared)
                    shared_written = True
                _write_world(conn, "entry", world["entries"])
                _write_world(conn, "group", world["groups"])
        except BaseException:
            if shared_written:
                pose_catalog.write_shared_document("expression", original)
            raise
        after_write()
        return result


def _store(value):
    if value not in pose_catalog.STORES:
        raise ExpressionSetError("Store must be shared or world")
    return value


def _key(value):
    from app.core.pose_catalog_edit import validate_key
    return validate_key(value)


def _membership_groups(shared, world, set_id, store, spec):
    """Keep Shared membership valid independently of the current World override."""
    if store == "shared":
        if set_id not in shared["groups"]:
            raise ExpressionSetError("Publish the World-only expression set to Shared before publishing individual members")
        groups = [shared["groups"][set_id]]
        if set_id in world["groups"]:
            groups.append(world["groups"][set_id])
        return groups
    group = world["groups"].setdefault(set_id, {
        "label": spec.label, "default": spec.default,
        "lora": spec.lora, "lora_strength": spec.lora_strength, "members": list(spec.members)})
    return [group]


def replace_set(set_id: str, document: Mapping, *, store: str) -> None:
    sid, store = _key(set_id), _store(store)
    def change(shared, world, conn):
        doc = world if store == "world" else shared
        members = list(document.get("members") or [])
        for key, entry in (document.get("entries") or {}).items():
            key = _key(key)
            if key in _snapshot(shared, world).entries:
                raise ExpressionSetError(f"Expression '{key}' already exists", 409)
            doc["entries"][key] = {"label": str(entry.get("label") or key),
                                     "prompt": str(entry.get("prompt") or "").strip(),
                                     "synonyms": list(entry.get("synonyms") or [])}
            if key not in members:
                members.append(key)
        doc["groups"][sid] = {"label": str(document.get("label") or sid),
                              "default": str(document.get("default") or ""),
                              "lora": str(document.get("lora") or "").strip(),
                              "lora_strength": _strength(document.get("lora_strength")),
                              "members": members}
        if store == "shared":
            for key in list(members):
                if key not in shared["entries"] and key in world["entries"]:
                    shared["entries"][key] = world["entries"].pop(key)
                elif key not in shared["entries"] and key in _snapshot(shared, world).entries:
                    members.remove(key)   # a package's: it joins the set by itself
            world["groups"].pop(sid, None)
    _edit(change)


def delete_set(set_id: str, *, store: str) -> None:
    sid, store = _key(set_id), _store(store)
    def change(shared, world, conn):
        doc = world if store == "world" else shared
        if sid not in doc["groups"]:
            raise ExpressionSetError("Expression set not found", 404)
        revealed = store == "world" and sid in shared["groups"]
        if not revealed:
            if sid in SHIPPED_SETS:
                raise ExpressionSetError("Shipped expression sets cannot be deleted")
            for row in conn.execute("SELECT name, profile_json FROM characters"):
                if json.loads(row[1] or "{}").get("expression_set") == sid:
                    raise ExpressionSetError(f"Expression set is selected by '{row[0]}'", 409)
        old = doc["groups"].pop(sid)
        if revealed:
            for key in set(old["members"]) - set(shared["groups"][sid]["members"]):
                world["entries"].pop(key, None)
        else:
            members = set(old["members"])
            if store == "shared":
                override = world["groups"].pop(sid, None)
                if override:
                    members.update(override["members"])
            for layer in (shared, world):
                for key in members:
                    layer["entries"].pop(key, None)
    _edit(change)


def parse_import_lines(text: str):
    """``Label | prompt`` per line; a leading number column (``12 | Label |
    prompt``, the layout LoRA pages publish their trigger tables in) is
    ignored. Returns ``(rows, errors)`` with rows ``(label, prompt)``."""
    rows, errors = [], []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        parts = [p.strip() for p in line.split("|")]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if len(parts) == 3 and parts[0].isdigit():
            parts = parts[1:]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            errors.append(f"line {n}: expected 'Label | prompt'")
            continue
        rows.append((parts[0], parts[1]))
    return rows, errors


def _slug(label: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def import_entries(set_id: str, text: str) -> dict:
    """Bulk-create expressions in one set from pasted ``Label | prompt``
    lines, in ONE catalog transaction (all or nothing). Keys are
    ``<set>_<label slug>``; the label becomes the synonym unless another
    member of the set already answers to it. Keys that already exist are
    skipped and reported. The entries go into the set's own store."""
    rows, errors = parse_import_lines(text)
    if errors:
        raise ExpressionSetError("; ".join(errors[:5]))
    if not rows:
        raise ExpressionSetError("Nothing to import")
    sid = _key(set_id)
    def change(shared, world, conn):
        effective = _snapshot(shared, world)
        spec = effective.sets.get(sid)
        if spec is None:
            raise ExpressionSetError("Unknown expression set", 404)
        layer = world if spec.store == "world" else shared
        groups = _membership_groups(shared, world, sid, spec.store, spec)
        taken = {alias for key in spec.members
                 for alias in (key, *effective.entries[key]["synonyms"])}
        created, skipped = [], []
        for label, prompt in rows:
            slug = _slug(label)
            key = _key(f"{sid}_{slug}") if slug else ""
            if not key or key in effective.entries or key in layer["entries"]:
                skipped.append(label)
                continue
            synonyms = []
            for alias in dict.fromkeys((label.lower(), label.lower().replace("-", " "))):
                if alias not in taken:
                    synonyms.append(alias)
                    taken.add(alias)
            taken.add(key)
            layer["entries"][key] = {"label": label, "prompt": prompt, "synonyms": synonyms}
            for group in groups:
                group["members"].append(key)
            created.append(key)
        return {"created": len(created), "skipped": skipped}
    return _edit(change)


def edit_entry(action: str, key: str, body: Mapping, *, set_id: str):
    key = _key(key)
    def change(shared, world, conn):
        effective = _snapshot(shared, world)
        spec = effective.sets.get(set_id)
        if spec is None:
            raise ExpressionSetError("Unknown expression set")
        old = effective.entries.get(key)
        if action != "create" and (old is None or key not in spec.members):
            raise ExpressionSetError("Expression is not in the selected set", 404)
        if action == "create" and old is not None:
            raise ExpressionSetError("Expression already exists", 409)
        of_package = bool(old) and old["_store"] == PACKAGE_STORE
        if of_package and action in ("delete", "rename"):
            raise ExpressionSetError("This expression comes from a package and goes with it", 409)
        store = _store(body.get("store") or ("world" if of_package else old["_store"] if old else "shared"))
        layer = world if store == "world" else shared
        if action == "delete":
            actual_store = old["_store"]
            actual_layer = world if actual_store == "world" else shared
            groups = _membership_groups(shared, world, set_id, actual_store, spec)
            actual_layer["entries"].pop(key)
            if key not in _snapshot(shared, world).entries:
                for group in groups:
                    if key in group["members"]:
                        group["members"].remove(key)
        elif action == "rename":
            new = _key(body.get("new_key"))
            if new in effective.entries:
                raise ExpressionSetError("Expression already exists", 409)
            if key in shared["entries"]:
                for group in _membership_groups(shared, world, set_id, "shared", spec):
                    if key not in group["members"]:
                        group["members"].append(key)
            for document in (shared, world):
                if key in document["entries"]:
                    document["entries"][new] = document["entries"].pop(key)
                for g in document["groups"].values():
                    g["members"] = [new if k == key else k for k in g["members"]]
                    if g["default"] == key:
                        g["default"] = new
            conn.execute("UPDATE pose_candidates SET nearest_key=? WHERE axis='expression' AND set_id=? AND nearest_key=?", (new, set_id, key))
            return new
        else:
            entry = dict(old or {})
            entry.pop("_store", None)
            for field in ("label", "prompt", "synonyms"):
                if field in body:
                    entry[field] = list(body[field]) if field == "synonyms" else str(body[field]).strip()
            if not entry.get("prompt"):
                raise ExpressionSetError("Expression prompt is required")
            entry["synonyms"] = [str(s).strip().lower() for s in entry.get("synonyms", [])]
            if store == "shared":
                # The effective entry, and so the editor's list, carries what the packages add: never into the file.
                own = shared["entries"].get(key, {}).get("synonyms", ())
                added = {alias for doc in _package_documents() for alias in doc["synonyms"].get(key, ())} - set(own)
                entry["synonyms"] = [alias for alias in entry["synonyms"] if alias not in added]
            groups = _membership_groups(shared, world, set_id, store, spec)
            layer["entries"][key] = entry
            for group in groups:
                if key not in group["members"]:
                    group["members"].append(key)
            if store == "shared" and old and old["_store"] == "world":
                world["entries"].pop(key, None)
        return key
    return _edit(change)


_embedding_maps = {}
_embedding_maps_lock = threading.Lock()
#: One computation per ``(revision, set, model)`` at a time — the start-up
#: warm-up and every request share it (see ``pose_catalog._ALIAS_FLIGHTS``).
_ALIAS_FLIGHTS = SingleFlight("expression-alias-embeddings")


def alias_embeddings(catalog, spec, embed_fn, *, wait: bool = True,
                     model_key=None):
    """One set's ``{alias: vector}``, cached under its captured catalog/model
    identity and computed by ONE thread at a time (batched through
    ``embedding.embed_map``, pinned to that model id); other callers of the
    same key wait for it. ``model_key`` is the model id the caller already
    read (``None`` reads it here).

    ``wait=False`` never waits: a cold map returns ``None`` and is computed in
    the background instead."""
    if model_key is None:
        model_key = pose_catalog._embed_model_key(embed_fn)
    cache_key = (catalog.revision, spec.id, model_key)
    cached = _embedding_maps.get(cache_key)
    if cached is not None:
        return cached

    def compute():
        cached = _embedding_maps.get(cache_key)
        if cached is not None:
            return cached
        aliases = {alias for key in spec.members
                   for alias in (key, *catalog.entries[key]["synonyms"])}
        vectors = embedding.embed_map(sorted(aliases), embed_fn, model_id=model_key)
        if vectors:
            with _embedding_maps_lock:
                if len(_embedding_maps) >= 64:
                    _embedding_maps.clear()
                _embedding_maps[cache_key] = vectors
        return vectors

    if not wait:
        _ALIAS_FLIGHTS.kick(cache_key, compute)
        return None
    return _ALIAS_FLIGHTS.do(cache_key, compute) or {}


def resolve_text(text: str, *, set_id: str, embed_fn=None, wait: bool = True):
    """Resolve within one immutable set, rejecting stale decision answers.

    ``wait=False`` (request path) never waits on an embedding or the decision
    model: an exact alias still answers, anything else returns the set
    default with ``how == "cold"`` — no candidate, no decision record — and
    the set's alias map is warmed in the background. A caller that wants the
    real match later resolves again with ``wait=True`` (the memo of
    ``expression_pose_maps.resolve_expression_key`` does that in the
    background)."""
    import uuid
    from app.core import decision, decision_points
    cat = catalog_snapshot()
    spec = cat.sets.get(set_id)
    if spec is None:
        raise ExpressionSetError("A valid expression set is required")
    cleaned = (text or "").strip().lower()
    if not cleaned:
        return spec.default, "empty"
    aliases = {alias: key for key in spec.members
               for alias in (key, *cat.entries[key]["synonyms"])}
    if cleaned in aliases:
        return aliases[cleaned], "exact"
    fn = embed_fn or embedding.embed
    if not wait:
        alias_embeddings(cat, spec, fn, wait=False)
        return spec.default, "cold"
    point = decision_points.CATALOG_POINTS["expression"]
    dkey = f"expression:{set_id}:{uuid.uuid4().hex}"
    if decision.is_active(point):
        questions, then = decision_points.catalog_questions("expression", set_id=set_id)
        answer = decision.decide(point, {"text": cleaned, "expression_set": set_id},
                                 questions, key=dkey, then=then)
        chosen = answer.answers.get("entry") if answer else None
        if chosen is not None and catalog_snapshot().revision == cat.revision:
            if chosen.value in spec.members:
                decision.mark_taken(point, dkey)
                return chosen.value, "decision"
            if chosen.value == decision_points.NONE_KEY:
                decision.mark_taken(point, dkey)
                pose_catalog.record_candidate("expression", cleaned, "", None, set_id=set_id)
                return spec.default, "decision_none"
    # Query and alias map under ONE model id (see pose_catalog._resolve_by_embedding).
    model_key = pose_catalog._embed_model_key(fn)
    query = embedding.embedder_for(model_key, fn)(cleaned)
    vectors = alias_embeddings(cat, spec, fn, model_key=model_key)
    best_alias, score = "", 0.0
    if query:
        for alias, vector in vectors.items():
            similarity = embedding.cosine_similarity(query, vector)
            if similarity > score:
                best_alias, score = alias, similarity
    current = catalog_snapshot()
    if current.revision != cat.revision:
        current_spec = current.sets.get(set_id)
        if current_spec is None:
            raise ExpressionSetError("Expression set changed during matching", 409)
        return current_spec.default, "fallback"
    hit = aliases.get(best_alias)
    if hit and score >= pose_catalog.CATALOG_THRESHOLD:
        result, how = hit, "embedding"
    else:
        pose_catalog.record_candidate("expression", cleaned, hit or "", 1.0 - score if query else None, set_id=set_id)
        result, how = spec.default, "fallback"
    if decision.is_active(point):
        decision.record_outcome(point, dkey, {"entry": result if how == "embedding" else decision_points.NONE_KEY})
    return result, how


def approve_candidate(body):
    """Absorb one set-scoped candidate and its catalog update in one commit."""
    sid = str(body.get("set_id") or "")
    raw = str(body.get("raw_text") or "").strip().lower()
    def change(shared, world, conn):
        cat = _snapshot(shared, world)
        spec = cat.sets.get(sid)
        if spec is None or not raw:
            raise ExpressionSetError("Expression set and candidate text are required")
        if conn.execute("SELECT 1 FROM pose_candidates WHERE axis='expression' AND set_id=? AND raw_text=?", (sid, raw)).fetchone() is None:
            raise ExpressionSetError("Candidate not found in the selected set", 404)
        target = str(body.get("as_synonym_of") or "")
        if target:
            if target not in spec.members:
                raise ExpressionSetError("Target is not in the selected expression set")
            known = cat.entries[target]
            store = "world" if known["_store"] == PACKAGE_STORE else known["_store"]
            layer = world if store == "world" else shared
            entry = layer["entries"].setdefault(target, {
                "label": known["label"], "prompt": known["prompt"], "synonyms": list(known["synonyms"])})
            entry["synonyms"] = list(dict.fromkeys([*entry.get("synonyms", []), raw]))
            key = target
        else:
            key = _key(body.get("key"))
            if key in cat.entries:
                raise ExpressionSetError("Expression already exists", 409)
            store = _store(body.get("store") or "shared")
            layer = world if store == "world" else shared
            layer["entries"][key] = {"label": str(body.get("label") or key),
                                      "prompt": str(body.get("prompt") or "").strip(),
                                      "synonyms": list(dict.fromkeys([*body.get("synonyms", []), raw]))}
            for group in _membership_groups(shared, world, sid, store, spec):
                if key not in group["members"]:
                    group["members"].append(key)
        conn.execute("DELETE FROM pose_candidates WHERE axis='expression' AND set_id=? AND raw_text=?", (sid, raw))
        return {"status": "success", "axis": "expression", "set_id": sid, "key": key, "store": store}
    return _edit(change)
