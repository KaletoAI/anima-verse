"""One-time world and installation boot migrations extracted from ``app/server.py``.

Keeping these idempotent startup sweeps in a dedicated module keeps
``app/server.py`` focused on FastAPI assembly, middleware order, and service
lifespan orchestration.
"""
import threading

from app.core.log import get_logger

logger = get_logger("boot_migrations")


def _judge_fit_geometry() -> None:
    try:
        from app.core.fit_geometry_migration import judge_world
        judge_world()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Fit geometry judgement failed: %s", exc)


def run_boot_migrations() -> None:
    """Run idempotent schema-post boot migrations once ``db.init_schema()`` has completed."""
    # Retire hidden per-character backend bans; profile render matches stay intact.
    from app.core.image_backend_flags_migration import remove_character_backend_flags
    retired_backend_flags = remove_character_backend_flags()
    if retired_backend_flags:
        logger.info("Retired character backend flags removed: %d", retired_backend_flags)

    # One-time migration (2026-09-08): gitignored catalog overlay files -> world layer in world.db.
    try:
        from app.core.pose_catalog import migrate_catalog_overlay_once
        co = migrate_catalog_overlay_once()
        if any(co.values()):
            logger.info("Catalog overlay migrated into the world layer: %s", co)
    except Exception as coe:  # noqa: BLE001
        logger.warning("catalog overlay migration failed: %s", coe)

    # Boot sweep (2026-11-05): pooled temporary NPCs come back as strangers.
    try:
        from app.core.npc_pool import forget_pooled_history
        ph = forget_pooled_history()
        if ph:
            logger.info("NPC pool: own history cut for %d pooled sheet(s): %s", len(ph), ph)
    except Exception as phe:  # noqa: BLE001
        logger.warning("NPC pool history sweep failed: %s", phe)

    # Boot migration (2026-12-08, Ruling A13b): a temporary NPC's hair is its hair_appearance field, never a
    # hairstyle item — filled from its appearance once, minted hairstyles removed.
    try:
        from app.core.npc_hair import migrate_npc_hair
        nh = migrate_npc_hair()
        if any(nh.values()):
            logger.info("NPC hair migration: %s", nh)
    except Exception as nhe:  # noqa: BLE001
        logger.warning("NPC hair migration failed: %s", nhe)

    # Boot migration (2026-12-15): a top's / dress's / jacket's fit and sleeve_fit on the new scale (0 = on the skin).
    try:
        from app.core.fit_scale_migration import migrate_fit_scale_once
        fs = migrate_fit_scale_once()
        if fs["converted"] or fs["failed"]:
            logger.info("Fit scale migration: %s", fs)
    except Exception as fse:  # noqa: BLE001
        logger.warning("fit scale migration failed: %s", fse)

    # Boot migration (2026-11-03): a running interaction names its members, not a partner.
    from app.core.interaction_engine import migrate_members_once
    im = migrate_members_once()
    if im:
        logger.info("Interactions: %d profiles moved from partner to members", im)

    # Boot migration (2026-11-16, Ruling A159): contact target head_front -> mouth opening.
    try:
        from app.core.animation_clips import migrate_contact_target_words
        ct = migrate_contact_target_words()
        if ct:
            logger.info("Clip contact relations: head_front -> mouth in %d clip sidecar(s)", ct)
    except Exception as cte:  # noqa: BLE001
        logger.warning("contact target migration failed: %s", cte)

    # Boot migration (2026-11-20, Ruling A145): bend limits folded into one total per state.
    try:
        from app.core.animation_clips import migrate_bend_limits_total
        bl = migrate_bend_limits_total()
        if bl:
            logger.info("Clip bend limits: per-joint values folded into one total per state in %d clip sidecar(s)", bl)
    except Exception as ble:  # noqa: BLE001
        logger.warning("bend limits migration failed: %s", ble)

    # Boot migration (2026-11-22): partner B shift -> role_shift_cm.b.
    try:
        from app.core.animation_clips import migrate_partner_shift_roles
        ps = migrate_partner_shift_roles()
        if ps:
            logger.info("Clip role shifts: partner_shift_cm moved to role_shift_cm.b in %d clip sidecar(s)", ps)
    except Exception as pse:  # noqa: BLE001
        logger.warning("partner shift migration failed: %s", pse)

    # Boot migration (2026-11-23): partner_turn_deg/partner_yaw_deg -> role_turn_deg.b.
    try:
        from app.core.animation_clips import migrate_partner_turn_roles
        pt = migrate_partner_turn_roles()
        if pt:
            logger.info("Clip role turns: partner_turn_deg/partner_yaw_deg moved to role_turn_deg.b in %d clip sidecar(s)", pt)
    except Exception as pte:  # noqa: BLE001
        logger.warning("partner turn migration failed: %s", pte)

    # Boot migration (2026-11-02): pose field solo -> participants in the world layer.
    from app.core.pose_catalog import migrate_participants_once
    pm = migrate_participants_once()
    if pm:
        logger.info("Pose catalog: %d world entries moved from solo to participants", pm)

    from app.core.expression_sets_migration import migrate_catalog_metadata
    migrate_catalog_metadata()

    # Boot migration (2026-11-15, Ruling A107): off-path GLB fit-geometry judgement.
    threading.Thread(target=_judge_fit_geometry, name="fit-geometry-judgement", daemon=True).start()

    # Decision models: register core decision points at boot.
    import app.core.decision_points  # noqa: F401

    # One-time consolidation: per-world model_capabilities.json -> shared/config/model_capabilities.json.
    try:
        from app.core.model_capabilities_migration import migrate_model_capabilities_once
        mc = migrate_model_capabilities_once()
        if mc:
            logger.info("Model capabilities migration: %s", mc)
    except Exception as mce:  # noqa: BLE001
        logger.warning("model capabilities migration failed: %s", mce)

    # One-time cleanup: furnish jobs written before the need list existed, then the place in the key of every other one.
    try:
        from app.core.room_furnish import drop_legacy_jobs, key_jobs_by_place
        fj = drop_legacy_jobs()
        if fj:
            logger.info("Furnish jobs of the old proposal shape dropped: %d", fj)
        fk = key_jobs_by_place()
        if fk:
            logger.info("Furnish jobs keyed by room and place: %d", fk)
    except Exception as fje:  # noqa: BLE001
        logger.warning("furnish legacy job cleanup failed: %s", fje)
