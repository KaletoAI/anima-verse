"""What the migrations of a boot change in a variant is no deviation: the base state follows them.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. app/server.py calls :func:`before_migrations` before the first of them and
:func:`after_migrations` after the last. Both compare build states (core.variant_units); what a sync does with the result: core.variant_sync.

The name of this module has no "migrat" in it on purpose: such modules are part of the engine stamp (core.engine_stamp), and nothing here
decides what a migration writes.
"""
from typing import Any, Dict, NamedTuple, Optional

from app.core import variant, variant_apply as apply
from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant_plan import current
from app.core.variant_units import NOT_COMPARED, PRESENT, Object, Unit, Units, parent_of, regrouped, same

logger = get_logger("variant_boot")


class _Unmigrated(NamedTuple):
    base: Units
    units: Units


_unmigrated: Optional[_Unmigrated] = None


def before_migrations() -> None:
    """Remember what the variant says before the migrations of this boot change it. What B says is brought into the units of this code first. Its tables may not have what this code adds to them.
    Does nothing in an ordinary world, and never stops the boot."""
    global _unmigrated
    _unmigrated = None
    if not variant.is_variant():
        return
    try:
        conn = get_connection()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='variant_base'").fetchone():
            if changes := regrouped(apply.read_base(conn)):
                with transaction() as writing:
                    apply.write_base(writing, changes)
            _unmigrated = _Unmigrated(apply.read_base(conn), current(conn, get_storage_dir()))
    except Exception as e:  # noqa: BLE001 — then what they change counts as changed here: too many deviations, never too few
        logger.error("What the migrations change could not be prepared, it will count as changed in this variant: %s", e, exc_info=True)


def after_migrations() -> None:
    """What the migrations changed since :func:`before_migrations` is no deviation: the base has had the same ones, or will."""
    global _unmigrated
    seen, _unmigrated = _unmigrated, None
    if seen is None:
        return
    try:
        followed = _migrated(seen.base, seen.units, current(get_connection(), get_storage_dir()))
        if followed:
            with transaction() as conn:
                apply.write_base(conn, followed)
            logger.info("Variant: the base state follows the migrations of this boot in %d fields", len(followed))
    except Exception as e:  # noqa: BLE001
        logger.error("What the migrations changed counts as changed in this variant: %s", e, exc_info=True)


def _migrated(base: Units, before: Units, after: Units) -> Dict[Unit, Any]:
    """What B says after the migrations, None = forget: the new value of every unit that was as in B, also when it was in neither.

    Not in an object that deviates, nor in what it lies in or what lies in it: a migration may have carried the deviation into another
    field, and B would call that the base's value, which the next sync then replaces. There B stays, and that sync finds what the base
    made of it: the same, or a conflict. An object deviates as well by being only here or only in the base: an added or hidden room counts
    in whatever is computed from the rooms of a place. So does a thing a player laid down or took away.

    One loss remains: a migration that copies an own value into ANOTHER record, a terrain type's colour into its areas say. That record was
    as in B, nothing tells where its new value comes from, B follows, and the next sync puts the base's value there without a conflict. A
    migration that does such a thing has to be judged for variants by whoever writes it."""
    def outermost(one: Object) -> Object:
        while (above := parent_of(*one)) is not None:
            one = above
        return one

    only_one = {unit[:2] for unit in {**base, **before} if unit[2] == PRESENT and (unit in base) != (unit in before)}       # hidden, or added here
    known = {unit[:2] for unit in base} - only_one
    touched = [unit for unit in {**base, **before, **after} if unit[:2] in known]
    own = {outermost(one) for one in (*only_one, *(unit[:2] for unit in touched if not same(unit, before.get(unit), base.get(unit))))}

    def as_in_base(unit: Unit) -> bool:
        if unit[2] in NOT_COMPARED.get(unit[0], ()):        # always "the same", but a sync asks for the value the base had
            return before.get(unit) == base.get(unit)
        return outermost(unit[:2]) not in own

    return {unit: after.get(unit) for unit in touched if before.get(unit) != after.get(unit) and base.get(unit) != after.get(unit)
            and as_in_base(unit)}
