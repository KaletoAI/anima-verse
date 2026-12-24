"""What the views of the Game-Admin say about the objects of a variant: which are not as the base built them (GET /admin/variant/marks).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 8. The comparison is variant_base.differences(), the one World Dev marks its lines with.
A page asks when a view opens and after it saved something, never in between, so every answer is a comparison of its own and says what is there now. The
ETag is that of the content: most of the time nothing has to be sent.
"""
import hashlib
import json
from collections import Counter
from typing import Any, Dict, Tuple

from app.core import variant_base
from app.core.variant_units import parent_of

PART = "part"
#: Bags of values and no objects: the lists of the tab Variant name what differs in them.
_NO_OBJECTS = ("config", "world_setup", "settings")


def marks() -> Dict[str, Any]:
    """{marks: {kind: {id: "own" | "only_here" | "part"}}, hidden: {kind: n}, revision}. The ids are those of variant_units. "part": the object is as the base has it, but something
    in it is not. Hidden objects have no row anywhere, so they are only counted, scenery by its type (viaduct,
    train_line, flight_path), and what lies in one goes without saying. Waits like variant_base.base_and_now()."""
    base, now = variant_base.base_and_now()
    found = {one: said for one, said in variant_base.differences(base, now).items() if one[0] not in _NO_OBJECTS}
    hidden = {one for one, said in found.items() if said == variant_base.HIDDEN}
    here: Dict[Tuple[str, str], str] = {**{one: PART for one in variant_base.around(found) - hidden}, **{one: said for one, said in found.items() if one not in hidden}}
    out: Dict[str, Dict[str, str]] = {}
    for (kind, ident), said in sorted(here.items()):
        out.setdefault(kind, {})[ident] = said
    counted = Counter(base.get((*one, "kind"), one[0]) if one[0] == "scenery" else one[0] for one in hidden if parent_of(*one) not in hidden)
    answer = {"marks": out, "hidden": dict(sorted(counted.items()))}
    return {**answer, "revision": hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:16]}
