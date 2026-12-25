"""One save for a stored model's extension groups: the model's own switches and tip settings
(``model3d_opts.extension_rig_models[signature]``) together with the character-wide motion values
(``model3d_opts.extension_motion``), in one read-modify-write of the profile.

A save names only what it changes, so two panels that show different groups of the same model never put back what the
other one stored meanwhile. Nothing is rebuilt: switches and tips wait for the next extension rebuild, motion values act
at once.
"""
from typing import Any, Dict

#: What a save may name per group: the first three belong to the stored model, ``motion`` to the character.
RIG_KEYS = ("enabled", "flip", "tip")
#: The value of a switch that is stored as the absence of its key, so that off -> on gives the fingerprint of before.
SWITCH_DEFAULTS = {"enabled": True, "flip": False}


def save_extension_settings(character_name: str, signature: str, groups: Any) -> Dict[str, Any]:
    """Merge ``{group id: {enabled, flip, tip, motion: {field: value}}}`` into the stored settings; each key is
    optional, ``tip`` None and a motion value None go back to the default. Returns the model options.

    ValueError (nothing stored) for a malformed value, a missing model or a tip of a group that has none;
    RuntimeError(``extension_tip.REBUILD_RUNNING``) while a rebuild of the character reads the model's settings."""
    from app.core import extension_tip, model3d
    from app.core.extension_rig import control_allowed, declared_motion_groups
    from app.core.keyed_lock import keyed_lock
    if not isinstance(groups, dict) or not groups or not all(isinstance(v, dict) and v for v in groups.values()):
        raise ValueError("extension group settings required")
    if any(set(values) - {*RIG_KEYS, "motion"} for values in groups.values()):
        raise ValueError("extension groups accept enabled, flip, tip and motion only")
    rig = any(key in values for values in groups.values() for key in RIG_KEYS)
    if rig and extension_tip.rebuild_running(character_name):
        raise RuntimeError(extension_tip.REBUILD_RUNNING)
    tips = [group for group, values in groups.items() if "tip" in values]
    if tips and set(tips) - {group["id"] for group in extension_tip._tip_groups(character_name, signature)}:
        raise ValueError("Not a tip group of this model")
    with keyed_lock("character_profile", character_name):
        options = model3d.get_model3d_options(character_name)
        updates: Dict[str, Any] = {}
        if rig:
            model = {k: dict(v) for k, v in ((options.get("extension_rig_models") or {}).get(signature) or {}).items()}
            for group, values in groups.items():
                own = model.setdefault(group, {})
                for key in RIG_KEYS:
                    if key not in values:
                        continue
                    if values[key] is SWITCH_DEFAULTS.get(key):
                        own.pop(key, None)
                    else:
                        own[key] = values[key]
            updates.update(signature=signature, extension_rig=model)
        if any("motion" in values for values in groups.values()):
            declarations = {group["id"]: group for group in declared_motion_groups()}
            # A field its package no longer offers would refuse the whole save: it goes with the next one.
            motion = {group: {k: v for k, v in (values or {}).items() if control_allowed(declarations.get(group, {}), k)}
                      for group, values in (options.get("extension_motion") or {}).items()}
            for group, values in groups.items():
                changes = values.get("motion", {})
                if not isinstance(changes, dict):
                    raise ValueError("motion must be an object of fields")
                merged = {**motion.get(group, {}), **changes}
                motion[group] = {k: v for k, v in merged.items() if v is not None}
            updates["extension_motion"] = motion
        return model3d.set_model3d_options(character_name, updates)
