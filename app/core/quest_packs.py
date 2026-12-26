"""Quest and story packs: reuse across worlds (quest stage 5).

A **quest pack** (``manifest.type == "quest"``) carries one library template (``db/quest.json``: the content fields
plus ``repeat`` and ``dependencies``) and, nested as ``props/<prop id>.zip``, every library prop a ``place_prop``
effect names. Its manifest lists the roles and, per pinned role (an *entity dependency*), the marketplace pack id of
the exact thing it needs as the marketplace publishes it (``character-<slug of the name>``, ``location-<slug>``,
``item-<slug>`` — content_io._pack_slug, lowercase; a room is its location's pack plus the room id) and the catalog type ids the template uses. A **story pack** (``"story"``) carries the frame
(``db/story.json``: title, premise, direction, chapter goals, approval) and its cast as character dependencies - no
runs, no generated chapters.

Import is two-phase and never trusts the pack: preview() reads it and answers what the admin has to decide,
import_pack() re-reads it and refuses (ImportRefused, nothing written) while

* a catalog type it uses is not registered here (``unknown_type``),
* a pinned role's entity is missing in this world and the admin did not bind that role to another entity in the dialog
  (``missing_dependency``, naming the pack and the catalog that offers it),
* a role is unbound or bound to something that does not exist (``unbound`` / the binding codes of
  ``quest_types.check_binding``).

Pinned roles that resolve here are bound to their entity; the admin binds the open roles and may rebind missing pinned
ones (the tool LLM may propose for open roles, suggest_bindings()). The imported template is a kept library template of
origin ``import`` whose dependencies are the confirmed bindings (pinning the new entity for any rebound role); it is
``ready`` when it validates, else ``draft``. A story import maps every cast name to a
character of this world and lands as a ``draft`` story.

Media of ``create_item`` / ``create_prop`` effects are generated per run (in the source world too), so nothing of
them travels; a ``place_prop`` library prop travels as its prop pack and is installed when missing.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
import zlib
from typing import Any, Dict, List, Optional, Tuple

from app.core import write_gate
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso

logger = get_logger("quest_packs")

PACK_TYPES = ("quest", "story")
#: Most prop packs one quest pack may carry.
MAX_EMBEDDED_PROPS = 16
#: Largest nested prop pack, bytes.
MAX_PROP_PACK_BYTES = 64 * 1024 * 1024
#: Largest manifest.json / db/*.json a pack may hold (uncompressed), bytes.
MAX_JSON_BYTES = 1024 * 1024
#: LLM task of the binding suggestion.
SUGGEST_TASK = "quest_import_bind"
SUGGEST_MAX_TOKENS = 600
#: Candidate caps in the suggestion prompt.
MAX_SUGGEST_CHARACTERS = 60
MAX_SUGGEST_LOCATIONS = 60
MAX_SUGGEST_ITEMS = 80


class ImportRefused(Exception):
    """An import the pack or the bindings do not allow; ``issues`` = [{path, code, message}]."""

    def __init__(self, issues: List[Dict[str, str]]):
        super().__init__("; ".join(str(i.get("message") or i.get("code")) for i in issues[:3]))
        self.issues = issues


def _issue(path: str, code: str, message: str) -> Dict[str, str]:
    return {"path": path, "code": code, "message": message}


# -- Pack ids ---------------------------------------------------------------

def _pack_id(pack_type: str, entity_id: str) -> str:
    """The id the marketplace publishes an entity under (marketplace_publish: type + slug of the entity id)."""
    from app.core.content_io import _pack_slug
    return f"{pack_type}-{_pack_slug(str(entity_id))}"


def pack_id_for(kind: str, binding: Dict[str, Any]) -> str:
    """The marketplace pack id of the entity a binding names ("" when the shape does not fit)."""
    b = binding if isinstance(binding, dict) else {}
    if kind == "character" and b.get("name"):
        return _pack_id("character", b["name"])
    if kind in ("location", "room") and b.get("location_id"):
        return _pack_id("location", b["location_id"])
    if kind == "item" and b.get("item_id"):
        return _pack_id("item", b["item_id"])
    return ""


def _entity_label(kind: str, binding: Dict[str, Any]) -> str:
    """A readable name of the bound entity in THIS world (falls back to the ids)."""
    b = binding if isinstance(binding, dict) else {}
    try:
        if kind == "character":
            return str(b.get("name") or "")
        if kind in ("location", "room"):
            from app.models.world import get_location_by_id, get_room_by_id
            loc = get_location_by_id(str(b.get("location_id") or ""))
            name = str((loc or {}).get("name") or b.get("location_id") or "")
            if kind == "room" and loc:
                room = get_room_by_id(loc, str(b.get("room_id") or ""))
                name = f"{name} / {(room or {}).get('name') or b.get('room_id')}"
            return name
        if kind == "item":
            from app.models.inventory import get_item
            item = get_item(str(b.get("item_id") or ""))
            return str((item or {}).get("name") or b.get("item_id") or "")
    except Exception:  # noqa: BLE001 - a label is cosmetic
        pass
    return " / ".join(str(v) for v in b.values())


# -- Export -----------------------------------------------------------------

def _effect_entries(template: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every effect entry of a template (setup, on_done, rewards); lists of the wrong shape are skipped."""
    def _list(value: Any) -> List[Any]:
        return value if isinstance(value, list) else []
    out: List[Any] = list(_list(template.get("setup_effects")))
    for step in _list(template.get("steps")):
        if isinstance(step, dict):
            out.extend(_list(step.get("on_done")))
    out.extend(_list(template.get("rewards")))
    return [e for e in out if isinstance(e, dict)]


def used_type_ids(template: Dict[str, Any]) -> List[str]:
    """Every catalog type id the template names (conditions, prerequisites, effects), sorted."""
    from app.core import quest_catalog, quest_engine
    ids = set()
    for _path, expr, _kinds, _where in quest_engine._expressions(template):
        if isinstance(expr, dict) and expr:
            try:
                for _lp, leaf in quest_catalog.walk(expr):
                    if isinstance(leaf.get("type"), str):
                        ids.add(leaf["type"])
            except Exception:  # noqa: BLE001 - a malformed expression is validate_template's report
                continue
    for entry in _effect_entries(template):
        if isinstance(entry.get("type"), str):
            ids.add(entry["type"])
    return sorted(ids)


def placed_prop_ids(template: Dict[str, Any]) -> List[str]:
    """The library prop ids the template's ``place_prop`` effects name, in order, without duplicates."""
    out: List[str] = []
    for entry in _effect_entries(template):
        if entry.get("type") != "place_prop":
            continue
        params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
        pid = params.get("prop_id")
        if isinstance(pid, str) and pid.strip() and pid.strip() not in out:
            out.append(pid.strip())
    return out


def _template_payload(tpl: Dict[str, Any]) -> Dict[str, Any]:
    from app.models import quests
    keys = quests.TEMPLATE_CONTENT_KEYS + quests.TEMPLATE_REUSE_KEYS
    return {k: tpl[k] for k in keys if k in tpl}


def export_quest(template_id: str) -> bytes:
    """The quest pack of a library template. ValueError for an unknown id or an unkept generated template."""
    from app.core import content_io, props, quest_engine
    from app.models import quests
    tpl = quests.get_template(template_id)
    if tpl is None:
        raise ValueError(f"quest template not found: {template_id!r}")
    if tpl.get("origin") in quests.GENERATED_ORIGINS and not tpl.get("kept"):
        raise ValueError("A generated quest is exported only after it was kept")
    data = _template_payload(tpl)
    kinds = {r.get("key"): r.get("kind") for r in data.get("roles") or [] if isinstance(r, dict)}
    deps = []
    for role, binding in quest_engine.dependency_bindings(data).items():
        kind = str(kinds.get(role) or "")
        deps.append({"role": role, "kind": kind, "binding": binding, "pack_id": pack_id_for(kind, binding),
                     "label": _entity_label(kind, binding)})
    embedded: List[Tuple[str, bytes]] = []
    for pid in placed_prop_ids(data)[:MAX_EMBEDDED_PROPS]:
        if props.get_prop(pid, read_only=True) is None:
            continue
        embedded.append((pid, content_io.export_prop_to_zip(pid)))
    manifest = {
        "version": content_io.MANIFEST_VERSION, "type": "quest", "template_id": template_id,
        "name": data.get("title") or template_id, "summary": data.get("summary") or "",
        "roles": [{"key": r.get("key"), "kind": r.get("kind"), "description": r.get("description") or ""}
                  for r in data.get("roles") or [] if isinstance(r, dict)],
        "dependencies": deps, "types": used_type_ids(data),
        "props": [pid for pid, _ in embedded], "exported_at": utc_now_iso(),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("db/quest.json", json.dumps(data, ensure_ascii=False, indent=2))
        for pid, blob in embedded:
            zf.writestr(f"props/{pid}.zip", blob)
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def export_story(story_id: str) -> bytes:
    """The story pack of a story frame. ValueError for an unknown id."""
    from app.core import content_io
    from app.models import quest_stories
    story = quest_stories.get_story(story_id)
    if story is None:
        raise ValueError(f"story not found: {story_id!r}")
    data = {k: story.get(k) for k in ("title", "premise", "direction", "cast_names", "chapters", "approval")}
    manifest = {
        "version": content_io.MANIFEST_VERSION, "type": "story", "story_id": story_id,
        "name": data.get("title") or story_id,
        "dependencies": [{"role": n, "kind": "character", "binding": {"name": n},
                          "pack_id": _pack_id("character", n), "label": n} for n in data.get("cast_names") or []],
        "exported_at": utc_now_iso(),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("db/story.json", json.dumps(data, ensure_ascii=False, indent=2))
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def pack_facts(pack_type: str, entity_id: str) -> Dict[str, Any]:
    """Marketplace preview of a quest or story (content_io.pack_preview): no picture, a few facts."""
    from app.models import quest_stories, quests
    if pack_type == "quest":
        tpl = quests.get_template(entity_id) or {}
        return {"image": None, "labels": {},
                "facts": {"roles": len(tpl.get("roles") or []), "steps": len(tpl.get("steps") or []),
                          "pinned": len(tpl.get("dependencies") or [])}}
    story = quest_stories.get_story(entity_id) or {}
    return {"image": None, "labels": {},
            "facts": {"chapters": len(story.get("chapters") or []), "cast": len(story.get("cast_names") or [])}}


# -- Reading a pack ---------------------------------------------------------

_SAFE_PROP_ENTRY = re.compile(r"^props/([A-Za-z0-9][A-Za-z0-9._-]{0,120})\.zip$")


def _read_json(zf: zipfile.ZipFile, name: str) -> Any:
    info = zf.getinfo(name)
    if info.file_size > MAX_JSON_BYTES:
        raise ValueError(f"{name} is larger than {MAX_JSON_BYTES // 1024} KiB")
    return json.loads(zf.read(info))


def read_pack(content: bytes, *, with_props: bool = True, only_props: Optional[List[str]] = None) -> Dict[str, Any]:
    """{type, manifest, data, props: {prop id: bytes}} of a quest or story pack. ValueError when it is none or is
    malformed (also for a JSON entry above MAX_JSON_BYTES or an unreadable member). With with_props=False the prop
    packs are only named (their bytes are b""); only_props reads just those prop ids."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            if "manifest.json" not in zf.namelist():
                raise ValueError("manifest.json missing - not a content pack")
            manifest = _read_json(zf, "manifest.json")
            if not isinstance(manifest, dict):
                raise ValueError("manifest.json is not an object")
            mtype = manifest.get("type")
            if mtype not in PACK_TYPES:
                raise ValueError(f"not a quest or story pack (type {mtype!r})")
            from app.core.content_io import MANIFEST_VERSION
            if manifest.get("version") != MANIFEST_VERSION:
                raise ValueError(f"unsupported manifest version: {manifest.get('version')!r}")
            data = _read_json(zf, "db/quest.json" if mtype == "quest" else "db/story.json")
            embedded: Dict[str, bytes] = {}
            for info in zf.infolist():
                m = _SAFE_PROP_ENTRY.match(info.filename)
                if not m or len(embedded) >= MAX_EMBEDDED_PROPS:
                    continue
                if info.file_size > MAX_PROP_PACK_BYTES:
                    raise ValueError(f"nested prop pack too large: {info.filename}")
                if only_props is not None and m.group(1) not in only_props:
                    continue
                embedded[m.group(1)] = zf.read(info) if with_props else b""
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, UnicodeError, json.JSONDecodeError, AttributeError,
            TypeError, NotImplementedError, RuntimeError, zlib.error, EOFError, RecursionError) as e:
        raise ValueError(f"Invalid quest pack: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("the pack's data is not an object")
    return {"type": mtype, "manifest": manifest, "data": data, "props": embedded}

def _template_from_pack(data: Dict[str, Any]) -> Dict[str, Any]:
    """The template fields of a pack, filtered to the storable keys and shape-checked."""
    from app.core import quest_engine
    tpl = _template_payload(data)
    problem = quest_engine.check_template_fields(tpl)
    if problem:
        raise ValueError(f"the quest in the pack is malformed: {problem}")
    if not isinstance(tpl.get("title"), str) or not tpl["title"].strip():
        raise ValueError("the quest in the pack has no title")
    if len(json.dumps(tpl, ensure_ascii=False).encode("utf-8")) > quest_engine.MAX_TEMPLATE_BYTES:
        raise ValueError("the quest in the pack is too large")
    return tpl


def _catalog_offers() -> Dict[str, List[str]]:
    """pack id -> names of the configured catalogs (cached listing) that offer it. Never raises."""
    out: Dict[str, List[str]] = {}
    try:
        from app.core import marketplace_catalog
        for cat in marketplace_catalog.list_catalogs():
            cached = marketplace_catalog.read_cache(cat["_id"]) or {}
            for p in cached.get("packs") or []:
                if isinstance(p, dict) and p.get("id"):
                    out.setdefault(str(p["id"]), []).append(str(cat.get("name") or cat["_id"]))
    except Exception as e:  # noqa: BLE001 - offers are a hint
        logger.debug("quest pack: catalog lookup failed: %s", e)
    return out


def _missing_issue(row: Dict[str, Any]) -> Dict[str, str]:
    where = f" (offered by {', '.join(row['offered_by'])})" if row["offered_by"] else ""
    what = row["pack_id"] or "an entity"
    if row["label"]:
        what += f" ({row['label']})"
    return _issue(f"roles.{row['key']}", "missing_dependency",
                  f"Role '{row['key']}' needs {what}, which this world lacks{where}")


def _quest_roles(tpl: Dict[str, Any], manifest: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """(role rows, refusal issues) of a quest pack against THIS world."""
    from app.core import quest_engine, quest_types
    pinned = quest_engine.dependency_bindings(tpl)
    deps = manifest.get("dependencies") if isinstance(manifest.get("dependencies"), list) else []
    meta = {d["role"]: d for d in deps if isinstance(d, dict) and isinstance(d.get("role"), str)}
    offers: Optional[Dict[str, List[str]]] = None
    rows: List[Dict[str, Any]] = []
    issues: List[Dict[str, str]] = []
    for role in tpl.get("roles") or []:
        if not isinstance(role, dict) or not role.get("key"):
            continue
        key, kind = str(role["key"]), str(role.get("kind") or "")
        row: Dict[str, Any] = {"key": key, "kind": kind, "description": str(role.get("description") or ""),
                               "status": "open", "binding": None, "pack_id": "", "label": "", "offered_by": [],
                               "rebindable": False}
        if key in pinned:
            binding = pinned[key]
            # The pack id follows the binding itself; the manifest only lends its label, and only when it
            # describes that same binding (the manifest is not trusted over db/quest.json).
            row["pack_id"] = pack_id_for(kind, binding)
            entry = meta.get(key) or {}
            row["label"] = str(entry.get("label") or "") if entry.get("binding") == binding else ""
            if quest_types.check_binding(kind, binding):
                if offers is None:
                    offers = _catalog_offers()
                row["status"] = "missing"
                row["rebindable"] = True
                row["offered_by"] = offers.get(row["pack_id"], [])
                issues.append(_missing_issue(row))
            else:
                row["status"] = "pinned"
                row["binding"] = binding
                row["label"] = _entity_label(kind, binding)
        rows.append(row)
    return rows, issues


def _cast(data: Dict[str, Any]) -> List[str]:
    """The cast names of a story pack: the non-empty strings, each once."""
    raw = data.get("cast_names") if isinstance(data.get("cast_names"), list) else []
    out: List[str] = []
    for n in raw:
        if isinstance(n, str) and n.strip() and n not in out:
            out.append(n)
    return out


def _story_roles(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    from app.models.character import list_available_characters
    roster = set(list_available_characters() or [])
    rows = []
    for n in _cast(data):
        here = n in roster
        rows.append({"key": n, "kind": "character", "description": "Cast member",
                     "status": "pinned" if here else "open", "binding": {"name": n} if here else None,
                     "pack_id": _pack_id("character", n), "label": n if here else "", "offered_by": [],
                     "rebindable": False})
    return rows


def preview(content: bytes) -> Dict[str, Any]:
    """What an import of ``content`` needs: roles with status pinned / missing (rebindable=True) / open, the unknown
    types, the nested props, and the refusal issues for an import without bindings. ValueError for a pack that is no
    quest/story pack. A story's cast members are roles that may be rebound (pinned = the same name exists here)."""
    from app.core import props, quest_engine
    pack = read_pack(content, with_props=False)
    manifest, data = pack["manifest"], pack["data"]
    if pack["type"] == "story":
        return {"type": "story", "name": str(data.get("title") or manifest.get("name") or ""),
                "summary": str(data.get("premise") or ""), "roles": _story_roles(data),
                "unknown_types": [], "props": [], "issues": [], "validation": []}
    tpl = _template_from_pack(data)
    validation = quest_engine.validate_template(tpl)
    unknown = [i for i in validation if i.get("code") == "unknown_type"]
    rows, dep_issues = _quest_roles(tpl, manifest)
    wanted = set(placed_prop_ids(tpl))
    prop_rows = [{"prop_id": pid, "present": props.get_prop(pid, read_only=True) is not None}
                 for pid in pack["props"] if pid in wanted]
    return {"type": "quest", "name": str(tpl.get("title") or ""), "summary": str(tpl.get("summary") or ""),
            "roles": rows, "unknown_types": [i["message"] for i in unknown], "props": prop_rows,
            "issues": unknown + dep_issues,
            "validation": [i for i in validation if i.get("code") != "unknown_type"]}


# -- Import -----------------------------------------------------------------

def _clean_bindings(raw: Any) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for key, b in (raw.items() if isinstance(raw, dict) else []):
        if isinstance(key, str) and isinstance(b, dict):
            out[key] = {str(k): str(v) for k, v in b.items() if isinstance(v, str) and v.strip()}
    return out


def _binding_of_kind(kind: str, binding: Dict[str, str]) -> Dict[str, str]:
    """Only the binding keys the role kind uses (D6 shape); anything else in a sent binding is dropped."""
    from app.core.quest_types import _BINDING_KEYS
    keys = _BINDING_KEYS.get(kind) or ()
    return {k: binding[k] for k in keys if k in binding}


@write_gate.writing()
def import_pack(content: bytes, bindings: Any = None) -> Dict[str, Any]:
    """Import a quest or story pack with the admin's ``bindings`` (role key / cast name -> binding).

    Returns {"type": "quest", "template"} or {"type": "story", "story"}. Raises ImportRefused (nothing written)
    or ValueError (not a readable pack)."""
    from app.core import quest_engine, quest_types
    from app.models import quests
    pack = read_pack(content, with_props=False)
    chosen = _clean_bindings(bindings)
    if pack["type"] == "story":
        return _import_story(pack["data"], chosen)
    tpl = _template_from_pack(pack["data"])
    wanted = placed_prop_ids(tpl)
    used_type_ids(tpl)  # walks every expression and effect list: a malformed one fails here, before any write
    issues = [i for i in quest_engine.validate_template(tpl) if i.get("code") == "unknown_type"]
    rows, _dep_issues = _quest_roles(tpl, pack["manifest"])
    final: Dict[str, Dict[str, str]] = {}
    for row in rows:
        key = row["key"]
        if row["status"] == "pinned":
            final[key] = {k: str(v) for k, v in row["binding"].items()}
            continue
        if row["status"] == "missing" and not chosen.get(key):
            issues.append(_missing_issue(row))
            continue
        b = _binding_of_kind(row["kind"], chosen.get(key) or {})
        if not b:
            issues.append(_issue(f"bindings.{key}", "unbound", f"Role '{key}' is not bound"))
            continue
        found = quest_types.check_binding(row["kind"], b)
        if found:
            issues.extend(_issue(f"bindings.{key}", str(f.code), str(f.message)) for f in found)
            continue
        final[key] = b
    issues.extend(quest_engine.retired_role_issues(tpl, final))
    if issues:
        raise ImportRefused(issues)
    tpl["dependencies"] = [{"role": k, "binding": v} for k, v in final.items()]
    # Props first only when the template itself can be stored: install them after it exists, so a failing store
    # leaves nothing behind (a failed prop install only makes the template's place_prop fail at run time).
    nested = read_pack(content, only_props=wanted)["props"] if wanted else {}
    created = quests.create_template(**tpl, origin="import", state="draft", kept=True)
    installed = _install_props(nested)
    if not quest_engine.validate_template(tpl) and not quest_engine.check_bindings(tpl, final):
        created = quests.update_template(created["id"], {"state": "ready"}, base_revision=created["revision"])
    logger.info("quest import: %s (%s) as %s, props installed %s", created["id"], created.get("title"),
                created["state"], installed)
    _changed()
    return {"type": "quest", "template": created}


def _changed() -> None:
    try:
        from app.core import quest_engine
        quest_engine._quests_changed()
    except Exception as e:  # noqa: BLE001 - a missed push is not an import failure
        logger.debug("quest import: change notice failed: %s", e)


def _install_props(embedded: Dict[str, bytes]) -> List[str]:
    """Install every nested prop pack whose prop is missing here; the installed ids."""
    from app.core import content_io, props
    done: List[str] = []
    for pid, blob in embedded.items():
        if props.get_prop(pid, read_only=True) is not None:
            continue
        try:
            content_io.import_prop_from_zip(blob, overwrite=False)
            done.append(pid)
        except FileExistsError:
            continue
        except Exception as e:  # noqa: BLE001 - one broken nested prop never undoes the imported quest
            logger.warning("quest import: prop %s not installed: %s", pid, e)
    return done


def _import_story(data: Dict[str, Any], chosen: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
    from app.core import quest_types
    from app.core.variant_gate import RETIRED_TEXT, inactive_reason
    from app.models import quest_stories
    issues: List[Dict[str, str]] = []
    cast: List[str] = []
    for name in _cast(data):
        b = _binding_of_kind("character", chosen.get(name) or {"name": name})
        if not b or quest_types.check_binding("character", b):
            code = "unbound" if name not in chosen else "unknown_character"
            issues.append(_issue(f"bindings.{name}", code,
                                 f"Cast member '{name}' is not bound to a character of this world"))
            continue
        reason = inactive_reason(b["name"])
        if reason:
            issues.append(_issue(f"bindings.{name}", "character_retired", RETIRED_TEXT.format(name=b["name"], reason=reason)))
            continue
        if b["name"] in cast:
            issues.append(_issue(f"bindings.{name}", "duplicate",
                                 f"'{b['name']}' is bound to two cast members"))
            continue
        cast.append(b["name"])
    if issues:
        raise ImportRefused(issues)
    text = {k: (data.get(k) if isinstance(data.get(k), str) else "") for k in ("title", "premise", "direction")}
    chapters = data.get("chapters") if isinstance(data.get("chapters"), list) else []
    story = quest_stories.create_story(
        title=text["title"].strip() or "Imported story", premise=text["premise"], direction=text["direction"],
        cast_names=cast, chapters=chapters, approval="manual" if data.get("approval") == "manual" else "auto")
    logger.info("story import: %s (%s)", story["id"], story.get("title"))
    _changed()
    return {"type": "story", "story": story}

def install_without_binding(content: bytes) -> Dict[str, Any]:
    """The marketplace one-click install: succeeds only when nothing needs binding, else ImportRefused with
    code ``needs_binding`` (the import then goes through the binding dialog)."""
    info = preview(content)
    if info["issues"]:
        raise ImportRefused(info["issues"])
    open_roles = [r["key"] for r in info["roles"] if r["status"] == "open"]
    if open_roles:
        raise ImportRefused([_issue("roles", "needs_binding",
                                    f"Bind the roles first ({', '.join(open_roles)}) in the import dialog")])
    return import_pack(content, {})


# -- LLM suggestion ---------------------------------------------------------

def _world_lines() -> Dict[str, str]:
    from app.models.character import list_available_characters
    from app.models.inventory import list_items
    from app.models.world import list_locations
    chars = sorted(list_available_characters() or [])[:MAX_SUGGEST_CHARACTERS]
    locs = []
    for loc in (list_locations() or [])[:MAX_SUGGEST_LOCATIONS]:
        rooms = ", ".join(f"{r.get('id')}={r.get('name') or r.get('id')}" for r in loc.get("rooms") or []
                          if isinstance(r, dict) and not str(r.get("id") or "").startswith("__"))
        desc = " ".join(str(loc.get("description") or "").split())[:160]
        locs.append(f"- {loc.get('id')}: {loc.get('name') or loc.get('id')}"
                    + (f" - {desc}" if desc else "") + (f" [rooms: {rooms}]" if rooms else ""))
    items = [f"- {i.get('id')}: {i.get('name') or i.get('id')}" for i in (list_items() or [])[:MAX_SUGGEST_ITEMS]
             if isinstance(i, dict)]
    return {"characters": "\n".join(f"- {c}" for c in chars), "locations": "\n".join(locs),
            "items": "\n".join(items)}


def parse_suggestion(text: str) -> Dict[str, Dict[str, str]]:
    """The bindings object of an LLM answer (the first JSON object, fenced or not); {} when there is none."""
    src = text or ""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", src, re.S) or re.search(r"(\{.*\})", src, re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(1))
    except ValueError:
        return {}
    return _clean_bindings(obj)


def suggest_bindings(content: bytes) -> Dict[str, Any]:
    """The tool LLM's proposal for the open roles of a pack: {"bindings": {role: binding}, "dropped": [role]}.
    Only proposals naming an existing entity of the right kind survive. Raises RuntimeError on an LLM failure."""
    from app.core import llm_router, quest_types
    from app.core.prompt_templates import render_task
    info = preview(content)
    open_rows = [r for r in info["roles"] if r["status"] == "open"]
    if not open_rows:
        return {"bindings": {}, "dropped": []}
    roles = "\n".join(f"- {r['key']} ({r['kind']}): {r['description'] or '-'}" for r in open_rows)
    world = _world_lines()
    system, user = render_task(SUGGEST_TASK, title=info["name"], summary=info["summary"], roles=roles,
                               characters=world["characters"], locations=world["locations"], items=world["items"])
    resp = llm_router.llm_call(SUGGEST_TASK, system, user, agent_name="quest_import", label="quest import binding",
                               max_tokens=SUGGEST_MAX_TOKENS)
    proposal = parse_suggestion(str(getattr(resp, "content", "") or ""))
    kinds = {r["key"]: r["kind"] for r in open_rows}
    good: Dict[str, Dict[str, str]] = {}
    dropped: List[str] = []
    for key, b in proposal.items():
        if key in kinds and not quest_types.check_binding(kinds[key], b):
            good[key] = b
        else:
            dropped.append(key)
    return {"bindings": good, "dropped": dropped}
