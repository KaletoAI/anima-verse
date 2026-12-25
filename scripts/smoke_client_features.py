#!/usr/bin/env python3
"""The package capability ``client.features`` (``app/core/client_features.py``) and its
worldmap root field ``client_features``.

Usage:
    ./.venv/bin/python scripts/smoke_client_features.py

Pure: the module is exercised with fake contributors registered through
``hooks.register_provider(..., multiple=True)`` under owners of this smoke and removed
again with ``hooks.unregister_owned_providers``. No world, no storage, no server; the
module reads no world DB, so nothing calls ``paths.init``.

Catalogue today: KNOWN = {"section_view"}. Expected, derived by hand from the rules
"collect every contributor, keep catalogue words only, sort, de-duplicate; a raising
contributor counts as nothing":

* no contributor                                         -> []
* one contributor answering ["section_view"]             -> ["section_view"]
* one contributor answering ["section_view", "zz_unknown", 7, None]
                                                         -> ["section_view"] (the three others are not
                                                            catalogue words; each is warned about once)
* a contributor that raises, next to one answering ["section_view"]
                                                         -> ["section_view"]
* a contributor that raises alone                        -> []
* two contributors both answering ["section_view", "section_view"]
                                                         -> ["section_view"] (one entry)
* a contributor answering None                           -> [] (``fn() or []``)
* after every smoke owner is unregistered                -> [] again

The worldmap wiring: ``worldmap_payload.build_worldmap_payload`` puts ``"client_features":
_client_features()`` at the payload root (checked on its source text; building a payload
needs a world and is ``smoke_docs_schnittstellen_3d.py``'s job, which holds the documented
root list against a built payload).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []
OWNERS = ("smoke_cf_a", "smoke_cf_b")


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def main() -> int:
    from app.core import hooks
    from app.core import client_features as cf

    def reset():
        for owner in OWNERS:
            hooks.unregister_owned_providers(owner)

    def reg(owner, fn):
        hooks.register_provider(cf.CAPABILITY, fn, owner=owner, multiple=True)

    def boom():
        raise RuntimeError("broken contributor")

    check("capability name", cf.CAPABILITY, "client.features")
    check("catalogue", sorted(cf.KNOWN), ["section_view"])
    reset()
    try:
        # A package of this checkout may have registered already (the packs are symlinked);
        # nothing here imports them, so the registry starts without contributors.
        check("no contributor", cf.enabled(), [])

        reg("smoke_cf_a", lambda: ["section_view"])
        check("one contributor", cf.enabled(), ["section_view"])

        reg("smoke_cf_a", lambda: ["section_view", "zz_unknown", 7, None])
        check("unknown words dropped", cf.enabled(), ["section_view"])

        reg("smoke_cf_a", lambda: ["section_view"])
        reg("smoke_cf_b", boom)
        check("raising contributor ignored", cf.enabled(), ["section_view"])
        reset()
        reg("smoke_cf_b", boom)
        check("raising contributor alone", cf.enabled(), [])

        reg("smoke_cf_a", lambda: ["section_view", "section_view"])
        reg("smoke_cf_b", lambda: ["section_view", "section_view"])
        check("duplicates collapse", cf.enabled(), ["section_view"])

        reset()
        reg("smoke_cf_a", lambda: None)
        check("None answer", cf.enabled(), [])
    finally:
        reset()
    check("after cleanup", cf.enabled(), [])

    # Read as text: importing worldmap_payload would reach the world DB modules.
    src = (ROOT / "app" / "core" / "worldmap_payload.py").read_text(encoding="utf-8")
    start = src.index("def build_worldmap_payload(")
    end = src.find("\ndef ", start + 1)
    src = src[start:end if end > 0 else None]
    check("worldmap root carries client_features",
          '"client_features": _client_features()' in src, True)
    check("worldmap imports the collector",
          "from app.core.client_features import enabled as _client_features" in src, True)

    print("\nsmoke_client_features: " + ("OK" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
