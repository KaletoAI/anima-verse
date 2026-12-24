"""Account-Verwaltung (Login, Settings, Character-Auswahl).

Each world has exactly one account stored in the DB (account table, id=1).
Personal data (appearance, hobbies, etc.) lives in the character profile.
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import json
import bcrypt
from datetime import datetime

from app.core.timeutils import utc_now_iso

from app.core.paths import get_storage_dir, get_account_path
from app.core.db import get_connection, transaction


def _default_profile() -> Dict[str, Any]:
    return {
        "user_name": "",
        "password_hash": "",
        "system_language": "de",
        "translation_mode": "native",
        "default_character": "",
        "active_character": "",
    }


def get_user_profile() -> Dict[str, Any]:
    """Load the account profile from DB (Fallback: account.json)."""
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT user_name, password_hash, theme, settings FROM account WHERE id=1"
        ).fetchone()
        if row:
            profile = {}
            try:
                profile = json.loads(row[3] or "{}")
            except Exception:
                pass
            profile["user_name"] = row[0] or ""
            profile["password_hash"] = row[1] or ""
            if row[2]:
                profile["theme"] = row[2]
            return profile
    except Exception:
        pass

    # Fallback: JSON-Datei
    path = get_account_path()
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            pass

    return _default_profile()


def save_user_profile(profile: Dict[str, Any]):
    """Save the account profile to DB and account.json backup."""
    # Settings-Blob: alle Keys ausser Standard-Felder
    settings = {k: v for k, v in profile.items()
                if k not in ("user_name", "password_hash", "theme")}
    now = utc_now_iso()
    try:
        with transaction() as conn:
            conn.execute("""
                INSERT INTO account (id, user_name, password_hash, theme, settings, updated_at)
                VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    user_name=excluded.user_name,
                    password_hash=excluded.password_hash,
                    theme=excluded.theme,
                    settings=excluded.settings,
                    updated_at=excluded.updated_at
            """, (
                profile.get("user_name", ""),
                profile.get("password_hash", ""),
                profile.get("theme", ""),
                json.dumps(settings, ensure_ascii=False),
                now,
            ))
    except Exception as e:
        from app.core.log import get_logger
        get_logger("account").error("save_user_profile DB-Fehler: %s", e)


# Login names that must NEVER leak through as a character/speaker — they would
# otherwise show up in chat_messages.partner, relationships.from_char and in
# prompt templates as "what admin said...". ONE source of truth: the same set
# is the login half of app.core.character_name.RESERVED_NAMES, which is what a
# new character may not be called (that module imports nothing from app, so
# there is no cycle to declare a second copy for any more).
from app.core.character_name import RESERVED_LOGIN_NAMES as _RESERVED_LOGIN_NAMES


def get_player_identity(default: str = "user") -> str:
    """Sichere Spieler-Identitaet fuer Character-Kontexte (Prompts,
    chat_messages.partner, Relationships, Memories).

    Bevorzugt den vom Player gewaehlten Avatar (``get_active_character``).
    Wenn der nicht gesetzt ist oder einen reservierten Login-Namen
    zurueckgibt, wird ``default`` verwendet — niemals der Account-Login
    (z.B. "admin"), der sonst als pseudo-Character in die Welt leaken
    wuerde.

    The login name itself is not a person in the world; it is read
    directly from the ``users`` table where authentication needs it.
    """
    ac = (get_active_character() or "").strip()
    if ac and ac.lower() not in _RESERVED_LOGIN_NAMES:
        return ac
    return default


#: The two account settings the Player UI edits under "Language"
#: (GET/POST /account/language). ``native`` = the characters answer in the
#: account language directly; ``translate`` = they write in their own language
#: and the translation layer handles the rest, so no language instruction goes
#: into the prompt at all.
TRANSLATION_MODES = ("native", "translate")
DEFAULT_SYSTEM_LANGUAGE = "de"
DEFAULT_TRANSLATION_MODE = "native"


def get_language_settings() -> Dict[str, str]:
    """The account's ``system_language`` + ``translation_mode``, defaults filled."""
    profile = get_user_profile()
    return {
        "system_language": (profile.get("system_language")
                            or DEFAULT_SYSTEM_LANGUAGE),
        "translation_mode": (profile.get("translation_mode")
                             or DEFAULT_TRANSLATION_MODE),
    }


def save_language_settings(system_language: str, translation_mode: str) -> None:
    """Persist both language settings in one read-modify-write.

    Serialized against the other account-profile writers
    (``set_active_character``, the notification settings) — the whole settings
    blob is rewritten, so an unlocked RMW would drop the other writer's key.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("account_profile", "1"):
        profile = get_user_profile()
        profile["system_language"] = system_language
        profile["translation_mode"] = translation_mode
        save_user_profile(profile)


def get_user_language_instruction() -> str:
    """Derives the language instruction from system_language + translation_mode."""
    from app.core.i18n import language_name

    settings = get_language_settings()
    if settings["translation_mode"] == "translate":
        return ""
    return f"Always respond in {language_name(settings['system_language'])}."


def _current_user_settings() -> Optional[Dict[str, Any]]:
    """Settings of the logged-in user from the middleware context.

    None without a request context (background tasks).
    """
    try:
        from app.core.auth_dependency import get_current_user_from_ctx
        user = get_current_user_from_ctx()
        return user.get("settings", {}) if user else None
    except Exception:
        return None


def _update_current_user_settings(updates: Dict[str, Any]) -> bool:
    """Updates the current user's settings. True when saved.

    SERIALIZED PER USER (``user_settings``). This merges into the WHOLE
    settings blob and writes it back, and its callers no longer run on the
    event loop (the routes moved into the threadpool 2026-08-24): the layout
    autosave, a named-layout save and an ``active_character`` switch can be in
    here at the same time, each having read the pre-state — the last write
    then wins for every key, silently dropping the others. The lock sits in
    HERE and not at the call sites so every caller is covered, including the
    ones that only pass a single key.
    """
    try:
        from app.core.auth_dependency import get_current_user_from_ctx
        from app.core.keyed_lock import keyed_lock
        from app.core.users import update_user
        user = get_current_user_from_ctx()
        if not user:
            return False
        # Keyed by the account (its id; the username is the fallback for a
        # context object that carries no id).
        key = str(user.get("id") or user.get("username") or "")
        with keyed_lock("user_settings", key):
            # The merge base is re-read INSIDE the lock. The context object
            # was filled when the request was authenticated, which is long
            # before this line — merging into that snapshot would reintroduce
            # exactly the lost update the lock is here to prevent.
            from app.core.users import get_user_by_id
            fresh = get_user_by_id(user["id"]) if user.get("id") else None
            settings = dict((fresh or user).get("settings") or {})
            settings.update(updates)
            update_user(user["id"], settings=settings)
            # Refresh the context cache so later reads see the change.
            user["settings"] = settings
        return True
    except Exception:
        return False


def _raw_active_character() -> str:
    """Roher, gespeicherter active_character des aktuellen Users — ohne den
    allowed[0]-Fallback von :func:`get_active_character`. Fuer Presence-
    Transitions, die den *tatsaechlich* gesteuerten Char brauchen."""
    us = _current_user_settings()
    if us is not None:
        return (us.get("active_character") or us.get("current_character") or "").strip()
    profile = get_user_profile()
    return (profile.get("active_character") or profile.get("current_character") or "").strip()


def _has_avatar_only_presence(character_name: str) -> bool:
    """True wenn der Character nur als Avatar in der Welt existiert
    (Behavior-Flag ``avatar_only_presence``)."""
    if not character_name:
        return False
    try:
        from app.models.character import get_character_config
        cfg = get_character_config(character_name) or {}
        return str(cfg.get("avatar_only_presence", "")).strip().lower() == "true"
    except Exception:
        return False


AWAY_NOTE_DEFAULT = "is away right now and cannot be reached"


def away_note(character_name: str) -> str:
    """The away line of a character that is out of the world, else "".

    A character with ``avatar_only_presence`` exists only while a player
    controls it; uncontrolled it is offmap. Other characters still remember
    and plan around it, so their prompts need to know it is gone — and why,
    in the words of the profile field ``away_note`` (a predicate that follows
    the name, e.g. "is travelling and will be back soon")."""
    if not _has_avatar_only_presence(character_name):
        return ""
    if is_player_controlled(character_name):
        return ""
    try:
        from app.models.character import get_character_config
        note = str((get_character_config(character_name) or {}).get("away_note") or "").strip()
    except Exception:
        note = ""
    return note or AWAY_NOTE_DEFAULT


def apply_presence_transition(old_avatar: str, new_avatar: str) -> None:
    """Avatar-only presence transition on an avatar switch/release.

    - When nobody controls the old avatar any more and it carries the flag,
      it disappears from the map (offmap, its last place remembered).
    - A new avatar with the flag appears at its last place / home / default.
    Depends on get_all_avatars() — so call it AFTER the settings update.
    """
    old_avatar = (old_avatar or "").strip()
    new_avatar = (new_avatar or "").strip()
    if old_avatar and old_avatar != new_avatar:
        # An open pair proposal addressed to (or made by) the released
        # character is now addressed to nobody: the player who would have
        # answered it in the UI is gone, and as an NPC it was never bumped
        # to answer on its own. Drop the question instead of leaving it to
        # rot until its window expires.
        try:
            from app.core.interaction_engine import clear_invites_for
            clear_invites_for(old_avatar)
        except Exception:
            from app.core.log import get_logger
            get_logger("account").debug(
                "clearing interaction invites of %s failed", old_avatar)
        # The released character is led by the server from now on: its world-map
        # row must not keep the stamp of its last report, or other clients would
        # keep driving it as a foreign avatar until it moves (plan E4, Task 6).
        # This one place covers release, logout and switch; a character another
        # session still controls keeps its stamp.
        try:
            if old_avatar not in get_all_avatars():
                from app.core import avatar_reports, party_trail
                avatar_reports.forget(old_avatar)
                party_trail.forget(old_avatar)
        except Exception:
            from app.core.log import get_logger
            get_logger("account").debug("dropping the report stamp of %s failed", old_avatar)
    try:
        if old_avatar and old_avatar != new_avatar and _has_avatar_only_presence(old_avatar):
            if old_avatar not in get_all_avatars():
                from app.models.character import enter_offmap_sleep
                enter_offmap_sleep(old_avatar)
        # Appearing is idempotent (a no-op when already on the map) and runs on
        # purpose for old == new too: every set_active_character/switch thereby
        # heals an avatar left off-map by accident (e.g. after the reaper).
        if new_avatar and _has_avatar_only_presence(new_avatar):
            from app.models.character import appear_in_world
            appear_in_world(new_avatar)
    except Exception:
        from app.core.log import get_logger
        get_logger("account").exception("apply_presence_transition failed (%s -> %s)",
                                         old_avatar or "-", new_avatar or "-")


def _unless_retired(name: str) -> str:
    """``name``, or "" for a character retired in a world variant: nobody controls it, not even by a fallback. Read on
    every request, so only the status counts; the age is judged by ``set_active_character``."""
    from app.core.variant_gate import is_retired
    return "" if is_retired(name) else name


def _active_for_user(user: Optional[dict]) -> str:
    """Resolve settings, legacy settings, allowed characters, then account profile."""
    return _unless_retired(_stored_active_for_user(user))


def _stored_active_for_user(user: Optional[dict]) -> str:
    if user is not None:
        settings = user.get("settings") or {}
        if settings.get("avatar_released"):
            return ""
        active = settings.get("active_character") or settings.get("current_character") or ""
        allowed = user.get("allowed_characters") or []
        if active and (user.get("role") == "admin" or active in allowed):
            return active
        return allowed[0] if allowed else ""
    profile = get_user_profile()
    return profile.get("active_character") or profile.get("current_character") or ""


def get_active_character() -> str:
    """Return the controlled character using the request's resolved user."""
    try:
        from app.core.auth_dependency import get_current_user_from_ctx
        user = get_current_user_from_ctx()
    except Exception:
        user = None
    return _active_for_user(user)


def get_active_character_for_user(user_id: str) -> str:
    """Resolve a fresh user's allowed character for stream binding.

    Stream binding must never borrow the shared account profile: it could
    expose another user's private avatar and location topics, even to admins.
    """
    from app.core.users import get_user_by_id
    user = get_user_by_id(user_id)
    if not user:
        return ""
    settings = user.get("settings") or {}
    if settings.get("avatar_released"):
        return ""
    active = settings.get("active_character") or settings.get("current_character") or ""
    allowed = user.get("allowed_characters") or []
    if active and (user.get("role") == "admin" or active in allowed):
        return _unless_retired(active)
    return _unless_retired(allowed[0]) if allowed else ""


def set_active_character(character_name: str):
    """Set which character this player controls. Raises ``CharacterRetired`` for one retired in a world variant."""
    from app.core.variant_gate import require_active
    require_active(character_name)
    old = _raw_active_character()
    if _update_current_user_settings({
        "avatar_released": False,
        "spectator": False,
        "active_character": character_name,
        "default_character": character_name,
        "current_character": character_name,
    }):
        apply_presence_transition(old, character_name)
        return

    # Fallback: Account (kein Request-Context)
    profile = get_user_profile()
    profile["active_character"] = character_name
    if character_name:
        profile["default_character"] = character_name
    profile["current_character"] = character_name
    save_user_profile(profile)
    apply_presence_transition(old, character_name)


def release_active_character(*, spectate: bool = False) -> None:
    """Release control while keeping the default character for a later takeover.

    Clears ``active_character`` + ``current_character`` (so the character no
    longer counts as controlled) but keeps ``default_character`` for the next
    login, and runs the presence transition — an avatar-only character
    disappears with the logout.

    ``spectate`` (the explicit "Release avatar" / "Spectate" of
    ``POST /account/release-character``) also sets ``spectator``: an ADMIN with
    that flag stays a spectator across logins (``restore_avatar_on_login``).
    A logout releases WITHOUT it, so a playing admin gets the avatar back at
    the next login.

    Only for a request with a signed-in user: ``/auth/logout`` is public, and
    an anonymous call used to fall through to the legacy account row (id=1)
    and release ITS avatar.
    """
    from app.core.auth_dependency import get_current_user_from_ctx
    if not get_current_user_from_ctx():
        return
    from app.core.keyed_lock import keyed_lock
    old = get_active_character()
    # Fence a position report already in flight: either it finishes first, or
    # it observes the released identity before it can put the avatar back.
    with keyed_lock("avatar_state", old):
        changes = {
            "avatar_released": True,
            "active_character": "",
            "current_character": "",
        }
        if spectate:
            changes["spectator"] = True
        if _update_current_user_settings(changes):
            apply_presence_transition(old, "")


def restore_avatar_on_login(user: Dict[str, Any]) -> None:
    """On login, materialize the user's avatar and — if it is an avatar-only
    character lying off-map — bring it back into the world.

    Background: logout and the reaper clear ``active_character`` and put an
    avatar-only character off-map. The login only creates a session and does
    NOT call ``set_active_character``; ``get_active_character`` additionally
    masks the empty state with ``allowed[0]``. Without this step the avatar
    would stay off-map ("no room") and unusable.

    Runs in the login request, where there is no ``current_user_ctx`` yet —
    hence directly via ``user["id"]`` instead of ``set_active_character``.

    SERIALIZED PER USER like ``_update_current_user_settings``: the settings
    are re-read under ``keyed_lock("user_settings", <id>)`` and only the three
    avatar keys are merged — ``user`` was read when the password was checked,
    and merging into it would drop a layout save or an avatar switch of
    another session that landed in between. The lock is a leaf: the
    ``appear_in_world`` below runs after it is released.
    """
    try:
        from app.core.keyed_lock import keyed_lock
        from app.core.users import get_user_by_id, update_user
        user_id = str(user["id"])
        with keyed_lock("user_settings", user_id):
            fresh = get_user_by_id(user_id) or user
            settings = dict(fresh.get("settings") or {})
            resolved = (
                settings.get("active_character")
                or settings.get("current_character")
                or settings.get("default_character")
                or ""
            ).strip()
            allowed = fresh.get("allowed_characters") or []
            if (fresh.get("role") == "admin" and settings.get("avatar_released")
                    and settings.get("spectator")):
                # An admin who CHOSE to spectate stays a spectator across logins
                # until they take a character over again (user ruling
                # 2026-12-15); a logout alone sets no ``spectator``.
                user["settings"] = settings
                return
            if not resolved or (fresh.get("role") != "admin" and resolved not in allowed):
                resolved = (allowed[0] if allowed else "").strip()
            resolved = _unless_retired(resolved)
            # A fresh login ends a PLAYER's spectator mode, even without an allowed avatar.
            settings.update(avatar_released=False, spectator=False,
                            active_character=resolved, current_character=resolved)
            update_user(user_id, settings=settings)
        user["settings"] = settings
        if not resolved:
            return
        # Bring an avatar-only character back into the world (idempotent — no-op if already there).
        if _has_avatar_only_presence(resolved):
            from app.models.character import appear_in_world
            appear_in_world(resolved)
    except Exception:
        from app.core.log import get_logger
        get_logger("account").exception("restore_avatar_on_login fehlgeschlagen")


def reap_orphaned_avatars() -> int:
    """Release orphaned avatars: a user with an ``active_character`` but no
    valid (unexpired) session any more — e.g. a session timeout without a
    logout request — wrongly counts as controlling the character, which then
    stays present. The stale control is cleared here, and an avatar-only
    character that nobody controls any more is put off-map.

    Each clear runs under ``keyed_lock("user_settings", <id>)`` on a fresh
    read (only the two avatar keys change), and the user's session is checked
    again INSIDE the lock: a login between the session scan and the clear
    creates its session before it stores the avatar (``auth._login_sync``), so
    the re-check keeps a freshly logged-in avatar, and a layout save of the
    user is not overwritten by the list snapshot. The lock is a leaf: the
    off-map step runs after it is released.

    Runs periodically (periodic_jobs). Returns the number of characters that vanished.
    """
    try:
        from app.core.db import get_connection
        from app.core.keyed_lock import keyed_lock
        from app.core.users import get_user_by_id, list_users, update_user
        from app.core.timeutils import utc_now, parse_iso
    except Exception:
        return 0

    now = utc_now()

    def _live(exp: Any) -> bool:
        try:
            return bool(exp) and parse_iso(exp) > now
        except Exception:
            return False

    # user ids with a valid session
    active_uids: set = set()
    try:
        conn = get_connection()
        for r in conn.execute("SELECT user_id, expires_at FROM user_sessions").fetchall():
            uid = r["user_id"] if hasattr(r, "keys") else r[0]
            exp = r["expires_at"] if hasattr(r, "keys") else r[1]
            if _live(exp):
                active_uids.add(uid)
    except Exception:
        return 0

    # Users with an avatar but no live session -> release the control
    freed: set = set()
    try:
        for listed in list_users():
            uid = str(listed.get("id") or "")
            listed_settings = listed.get("settings") or {}
            if (not uid or uid in active_uids
                    or not (listed_settings.get("active_character")
                            or listed_settings.get("current_character"))):
                continue
            with keyed_lock("user_settings", uid):
                u = get_user_by_id(uid)
                if not u:
                    continue
                settings = dict(u.get("settings") or {})
                ac = (settings.get("active_character") or settings.get("current_character") or "").strip()
                if not ac:
                    continue
                rows = get_connection().execute(
                    "SELECT expires_at FROM user_sessions WHERE user_id=?", (uid,)).fetchall()
                if any(_live(r["expires_at"] if hasattr(r, "keys") else r[0]) for r in rows):
                    continue
                settings["active_character"] = ""
                settings["current_character"] = ""
                update_user(uid, settings=settings)
            freed.add(ac)
    except Exception:
        from app.core.log import get_logger
        get_logger("account").exception("reap_orphaned_avatars: release failed")
        return 0

    if not freed:
        return 0

    # Nobody drives the freed characters any more: drop their report stamps
    # (as apply_presence_transition does for release/logout/switch).
    from app.core import avatar_reports, party_trail
    try:
        still_driven = get_all_avatars()
    except Exception:
        still_driven = set()
    for ch in freed:
        if ch not in still_driven:
            avatar_reports.forget(ch)
            party_trail.forget(ch)

    # Avatar-only characters nobody controls any more -> off-map
    reaped = 0
    try:
        from app.models.character import enter_offmap_sleep
        still = get_all_avatars()
        for ch in freed:
            if _has_avatar_only_presence(ch) and ch not in still:
                if enter_offmap_sleep(ch):
                    reaped += 1
    except Exception:
        from app.core.log import get_logger
        get_logger("account").exception("reap_orphaned_avatars: off-map failed")
    return reaped


def get_default_character() -> str:
    """Return the character pre-selected at login."""
    return _unless_retired(_stored_default_character())


def _stored_default_character() -> str:
    us = _current_user_settings()
    if us is not None:
        dc = us.get("default_character") or us.get("current_character") or ""
        if dc:
            return dc
        try:
            from app.core.auth_dependency import get_current_user_from_ctx
            user = get_current_user_from_ctx()
            allowed = (user or {}).get("allowed_characters") or []
            if allowed:
                return allowed[0]
        except Exception:
            pass
    profile = get_user_profile()
    return (
        profile.get("default_character")
        or profile.get("current_character")
        or ""
    )


set_current_character = set_active_character
get_current_agent = get_active_character


def is_player_controlled(character_name: str) -> bool:
    """Check whether *character_name* is currently steered by a human player.

    Im Request-Kontext genuegt der aktive User. Im Background (AgentLoop,
    Scheduler) muss ueber alle Users iteriert werden — sonst wird ein
    Avatar in der Multi-User-DB faelschlicherweise als freier NPC
    behandelt.
    """
    if not character_name:
        return False
    return character_name in get_all_avatars()


def get_all_avatars() -> set:
    """Liefert die Menge aller Charaktere die aktuell als Avatar von
    irgendeinem User gesteuert werden.

    Quellen:
      1. ``users.settings.active_character`` fuer jeden registrierten User
      2. Fallback ``account.settings.active_character`` (Legacy-Single-User-Welten
         vor der Multi-User-Migration)

    Wird im Background-Context (AgentLoop-Eligibility, Scheduler-Skip)
    genutzt — funktioniert ohne Request-Kontext.
    """
    avatars: set = set()
    has_users = False
    try:
        from app.core.db import get_connection
        conn = get_connection()
        rows = conn.execute("SELECT settings FROM users").fetchall()
        has_users = bool(rows)
        for r in rows:
            settings_raw = r[0] if not hasattr(r, 'keys') else r["settings"]
            if not settings_raw:
                continue
            try:
                s = json.loads(settings_raw)
            except Exception:
                continue
            if s.get("avatar_released"):
                continue
            ac = (s.get("active_character") or s.get("current_character") or "").strip()
            if ac:
                avatars.add(ac)
    except Exception:
        pass
    # Registered users own control; an old shared row cannot keep a released avatar alive.
    if has_users:
        return avatars
    try:
        prof = get_user_profile()
        ac = (prof.get("active_character") or prof.get("current_character") or "").strip()
        if ac:
            avatars.add(ac)
    except Exception:
        pass
    return avatars


def get_user_gender() -> str:
    """Return the gender of the player's active character.

    The player is the AVATAR. Without one there is nobody whose gender could
    be meant — the old tail fallback read an ``account.gender`` key that has
    had no writer since the store routes were removed.
    """
    active = get_active_character()
    if active:
        try:
            from app.models.character import get_character_profile
            return get_character_profile(active).get("gender", "")
        except Exception:
            pass
    return ""


# --- Passwort-Verwaltung ---

def hash_password(password: str) -> str:
    """Hasht ein Passwort mit bcrypt"""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode('utf-8'), password_hash.encode('utf-8'))
    except Exception:
        return False


def set_user_password(password: str):
    profile = get_user_profile()
    profile["password_hash"] = hash_password(password)
    save_user_profile(profile)


def check_user_password(password: str) -> bool:
    profile = get_user_profile()
    password_hash = profile.get("password_hash", "")
    if not password_hash:
        return False
    return verify_password(password, password_hash)


def get_user_images_dir() -> Path:
    """Return the images directory of the player's active character."""
    active = get_active_character()
    if active:
        try:
            from app.models.character import get_character_images_dir
            return get_character_images_dir(active)
        except Exception:
            pass
    images_dir = get_storage_dir() / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    return images_dir


def get_user_profile_image() -> str:
    """Profile image file name of the player's active character.

    Empty without an avatar — the ``account.profile_image`` key the tail
    fallback used to read has had no writer since the store routes went.
    """
    active = get_active_character()
    if active:
        try:
            from app.models.character import get_character_profile_image
            return get_character_profile_image(active) or ""
        except Exception:
            pass
    return ""


def get_user_appearance() -> str:
    """Return the appearance of the player's active character (else "")."""
    active = get_active_character()
    if active:
        try:
            from app.models.character import get_character_profile
            char_profile = get_character_profile(active)
            appearance = char_profile.get("character_appearance", "")
            if appearance:
                if "{" in appearance:
                    from app.models.character_template import resolve_profile_tokens, get_template
                    template = get_template(char_profile.get("template", "human-default"))
                    return resolve_profile_tokens(
                        appearance, char_profile, template=template,
                        target_key="character_appearance",
                    )
                return appearance
        except Exception:
            pass

    # No avatar -> no person. ``account.user_appearance`` lost its only writer
    # with the store routes, so the old tail fallback could only ever serve a
    # value frozen in an existing world.
    return ""
