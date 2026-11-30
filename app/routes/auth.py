"""Authentication routes (multiuser phase 1).

Cookie-based sessions. Login sets the HttpOnly cookie, logout clears it; the
cookie helpers live in ``app.core.sessions`` because the middleware re-issues
the cookie on every sliding refresh.
"""
import ipaddress
import threading
import time
from collections import OrderedDict
from typing import Dict, Any, List, Tuple
from fastapi import APIRouter, Request, Response, HTTPException, Depends, status

from app.core.keyed_lock import keyed_lock
from app.core.log import get_logger
from app.core import sessions, users
from app.core.auth_dependency import (
    get_current_user, get_current_user_optional, require_admin)

logger = get_logger("auth")

router = APIRouter(prefix="/auth", tags=["authentication"])


# ── Login throttle ────────────────────────────────────────────────────
#
# bcrypt slows a guesser down but nothing ever stopped one. Five failures per
# (username, client IP) inside fifteen minutes and that pair is refused with
# 429 + Retry-After until the oldest failure ages out; a secondary per-username
# cap stops distributed IP rotation. Bounded OrderedDict caps memory under scans.
LOGIN_FAIL_LIMIT = 5
LOGIN_USER_FAIL_LIMIT = 20
LOGIN_FAIL_WINDOW_SECONDS = 15 * 60
MAX_THROTTLE_BUCKETS = 4096
MAX_BCRYPT_PASSWORD_BYTES = 72

_TRUSTED_PROXY_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)

_login_failures: "OrderedDict[Tuple[str, str], List[float]]" = OrderedDict()
_user_failures: "OrderedDict[str, List[float]]" = OrderedDict()
_login_failures_lock = threading.Lock()


def _prune_failures(stamps: List[float], now: float) -> List[float]:
    """The failures still inside the window. Pure."""
    return [t for t in stamps if now - t < LOGIN_FAIL_WINDOW_SECONDS]


def login_retry_after(stamps: List[float], now: float,
                      limit: int = LOGIN_FAIL_LIMIT) -> int:
    """Seconds to wait before the next attempt; 0 = go ahead. Pure.

    At the limit the block lifts when the OLDEST failure in the window ages
    out — so a locked-out pair waits at most the window length, and every
    further attempt while blocked does not extend it (it is not counted).
    """
    live = _prune_failures(stamps, now)
    if len(live) < limit:
        return 0
    return max(1, int(LOGIN_FAIL_WINDOW_SECONDS - (now - min(live))) + 1)


def _failure_key(username: str, client_ip: str) -> Tuple[str, str]:
    return (username.strip().lower(), client_ip or "")


def _check_throttle(key: Tuple[str, str]) -> None:
    now = time.monotonic()
    with _login_failures_lock:
        wait_pair = login_retry_after(_login_failures.get(key, []), now, LOGIN_FAIL_LIMIT)
        wait_user = login_retry_after(_user_failures.get(key[0], []), now, LOGIN_USER_FAIL_LIMIT)
        wait = max(wait_pair, wait_user)
    if wait > 0:
        logger.warning("Login throttled for %s (retry after %ss)", key[0], wait)
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )


def _bounded_put(table: "OrderedDict[Any, List[float]]", k: Any,
                 live: List[float], now: float) -> None:
    table[k] = live
    table.move_to_end(k)
    for old_k in [ok for ok, ov in table.items() if not _prune_failures(ov, now)]:
        del table[old_k]
    while len(table) > MAX_THROTTLE_BUCKETS:
        table.popitem(last=False)


def _record_failure(key: Tuple[str, str]) -> None:
    now = time.monotonic()
    with _login_failures_lock:
        live = _prune_failures(_login_failures.get(key, []), now)
        live.append(now)
        _bounded_put(_login_failures, key, live, now)

        u_live = _prune_failures(_user_failures.get(key[0], []), now)
        u_live.append(now)
        _bounded_put(_user_failures, key[0], u_live, now)


def _clear_failures(key: Tuple[str, str]) -> None:
    with _login_failures_lock:
        _login_failures.pop(key, None)
        _user_failures.pop(key[0], None)


def _is_trusted_proxy(peer_ip: str) -> bool:
    if not peer_ip:
        return False
    try:
        addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    return any(addr in net for net in _TRUSTED_PROXY_NETS)


def _client_ip(request: Request) -> str:
    """The caller's address. ``X-Forwarded-For`` only when peer is a trusted proxy."""
    peer = request.client.host if request.client else ""
    if _is_trusted_proxy(peer):
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip() or peer
    return peer


async def _read_json_object(request: Request) -> Dict[str, Any]:
    """Enforce same-site + ``Content-Type: application/json`` and parse a JSON object."""
    sec_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_site == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site state mutation refused")
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype != "application/json":
        raise HTTPException(status_code=415, detail="Content-Type must be application/json")
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    return data


@router.post("/login")
async def login(request: Request, response: Response) -> Dict[str, Any]:
    """Logs a user in and sets the session cookie."""
    import asyncio
    data = await _read_json_object(request)
    prior_token = request.cookies.get(sessions.SESSION_COOKIE_NAME) or ""
    return await asyncio.to_thread(
        _login_sync, response, data, _client_ip(request),
        sessions.request_is_secure(request), prior_token)


def _login_sync(response: Response, data: Any, client_ip: str = "",
                secure: bool = False, prior_token: str = "") -> Dict[str, Any]:
    """The blocking body of ``login`` — runs in the threadpool."""
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    if not username or not password:
        raise HTTPException(status_code=400, detail="Username and password required")
    if len(password.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise HTTPException(status_code=400, detail="Password exceeds maximum length (72 bytes)")

    key = _failure_key(username, client_ip)
    _check_throttle(key)

    user = users.check_user_password(username, password)
    if not user:
        _record_failure(key)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    _clear_failures(key)

    if prior_token:
        sessions.delete_session(prior_token)

    remember = data.get("remember") is True
    token = sessions.create_session(user["id"], remember=remember)
    users.touch_last_login(user["id"])
    ttl_hours = sessions.REMEMBER_TTL_DAYS * 24 if remember else sessions.SESSION_TTL_HOURS
    sessions.set_session_cookie(response, token, secure=secure, ttl_hours=ttl_hours)
    logger.info("Login: %s (role=%s)", user["username"], user["role"])

    # Avatar-only presence: materialize the avatar and (if offmap) bring it back,
    # otherwise it stays "roomless" after logout/reaper. See plan-avatar-only-presence.md.
    try:
        from app.models.account import restore_avatar_on_login
        restore_avatar_on_login(user)
    except Exception:
        logger.warning("restore_avatar_on_login failed for %s", user.get("username"))

    return {
        "status": "success",
        "user": {
            "id": user["id"],
            "username": user["username"],
            "role": user["role"],
            "allowed_characters": user["allowed_characters"],
        },
    }


@router.post("/logout")
def logout(request: Request, response: Response) -> Dict[str, Any]:
    """Logs out — deletes the session server-side and clears the cookie."""
    sec_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_site == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site state mutation refused")
    # Release the avatar (avatar-only characters vanish from the map with it).
    # Before delete_session, while the user is still in the request context.
    try:
        from app.models.account import release_active_character
        release_active_character()
    except Exception:
        pass
    token = request.cookies.get(sessions.SESSION_COOKIE_NAME)
    if token:
        sessions.delete_session(token)
    sessions.clear_session_cookie(response)
    return {"status": "success"}


@router.get("/status")
def auth_status(user = Depends(get_current_user_optional)) -> Dict[str, Any]:
    """Status without a 401 — the frontend asks whether a login is needed.

    ``world`` is the active world's name (the storage dir basename, the same
    value as the admin-only ``GET /admin/world-name``) for the 3D client's top
    bar. Only for a signed-in caller: the route is on the anonymous allowlist.
    """
    out: Dict[str, Any] = {"authenticated": user is not None, "user": user}
    if user is not None:
        from app.core.paths import get_storage_dir
        try:
            out["world"] = get_storage_dir().name
        except Exception:
            out["world"] = ""
    return out


@router.post("/password")
async def change_password(
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Changes the CALLER'S OWN password.

    ``/auth/login|logout|status`` are on the gate's public allowlist, this one
    deliberately is not — and ``Depends(get_current_user)`` is the second layer
    that keeps it a 401 for an anonymous caller even if the allowlist ever
    grows a ``/auth`` prefix rule.
    """
    import asyncio
    data = await _read_json_object(request)
    return await asyncio.to_thread(
        _change_password_sync, user, data, _client_ip(request),
        request.cookies.get(sessions.SESSION_COOKIE_NAME) or "")


def _change_password_sync(user: Dict[str, Any], data: Any, client_ip: str,
                          keep_token: str) -> Dict[str, Any]:
    """The blocking body of ``change_password`` — runs in the threadpool.

    The current password is verified through the very same throttle the login
    uses (same ``(username, client IP)`` key), because an endpoint that checks
    a password without one is a login form without a lock on it.

    Both values are stripped like ``_login_sync`` strips them: a password
    stored with surrounding whitespace could never be typed back in at the
    login form.
    """
    current = (data.get("current_password") or "").strip()
    new = (data.get("new_password") or "").strip()
    if not current:
        raise HTTPException(status_code=400,
                            detail="Current and new password are required")

    key = _failure_key(user["username"], client_ip)
    _check_throttle(key)

    if not users.check_user_password(user["username"], current):
        _record_failure(key)
        raise HTTPException(status_code=403, detail="Current password is wrong")
    _clear_failures(key)

    if not new:
        raise HTTPException(status_code=400,
                            detail="Current and new password are required")
    if len(new.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise HTTPException(status_code=400,
                            detail="Password exceeds maximum length (72 bytes)")

    if new == current:
        raise HTTPException(
            status_code=400,
            detail="The new password must differ from the current one")
    try:
        users.set_user_password(user["id"], new)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Every OTHER session still carries the credential that was just revoked.
    # The calling one survives, or the change would log the user out of the
    # page they changed it on.
    ended = sessions.delete_other_sessions(user["id"], keep_token)
    logger.info("Password changed: %s (%d other session(s) ended)",
                user["username"], ended)
    return {"status": "success", "sessions_ended": ended}


# ── User management (admin-only) ──────────────────────────────────────

@router.get("/users")
def list_users_route(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    return {"status": "success", "users": users.list_users()}


@router.post("/users")
async def create_user_route(
    request: Request,
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    import asyncio
    data = await _read_json_object(request)
    return await asyncio.to_thread(_create_user_route_sync, _, data)


def _create_user_route_sync(_: Dict[str, Any], data: Any) -> Dict[str, Any]:
    """The blocking body of ``create_user_route`` — runs in the threadpool."""
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    if len(password.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise HTTPException(status_code=400, detail="Password exceeds maximum length (72 bytes)")
    role = (data.get("role") or "user").strip()
    allowed = data.get("allowed_characters") or []
    try:
        user_id = users.create_user(username, password, role=role,
                                    allowed_characters=allowed)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "user_id": user_id}


@router.patch("/users/{user_id}")
async def update_user_route(
    user_id: str, request: Request,
    current: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    import asyncio
    data = await _read_json_object(request)
    return await asyncio.to_thread(
        _update_user_route_sync, user_id, current, data,
        request.cookies.get(sessions.SESSION_COOKIE_NAME) or "")


def _update_user_route_sync(user_id: str, current: Dict[str, Any],
                            data: Any, keep_token: str = "") -> Dict[str, Any]:
    """The blocking body of ``update_user_route`` — runs in the threadpool.

    The body carries ``base_revision`` (the user's ``revision`` from
    ``GET /auth/users``) and only the fields that changed. A user changed in
    between — by another admin, or by the player's own actions — answers
    409 ``stale`` and nothing is written; the answer carries the new
    ``revision``.
    """
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    data = dict(data)
    if "base_revision" not in data:
        raise HTTPException(status_code=428, detail={
            "code": "revision_required",
            "message": "base_revision missing — load the users first (GET /auth/users, field revision)"})
    base_revision = data.pop("base_revision")
    if not isinstance(base_revision, str):
        raise HTTPException(status_code=400, detail="base_revision must be a string")
    raw_password = data.pop("password", None)
    password = raw_password.strip() if isinstance(raw_password, str) else raw_password
    if isinstance(password, str) and len(password.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise HTTPException(status_code=400, detail="Password exceeds maximum length (72 bytes)")
    changed_password = bool(password)

    with keyed_lock("users_admin_guard", "global"):
        target = users.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="User not found")
        new_role = data.get("role")
        if (
            target.get("role") == users.ROLE_ADMIN
            and new_role is not None
            and new_role != users.ROLE_ADMIN
        ):
            admins = [u for u in users.list_users() if u.get("role") == users.ROLE_ADMIN]
            if len(admins) <= 1:
                raise HTTPException(status_code=400,
                                    detail="The last admin cannot be demoted")
        try:
            revision = users.update_user_checked(user_id, base_revision, data,
                                                 password=password or None)
        except users.UserStale:
            raise HTTPException(status_code=409, detail={
                "code": "stale",
                "message": "This user was changed since the page loaded it — reload and make the change again"})
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if revision is None:
            raise HTTPException(status_code=404, detail="User not found")

    # A reset revokes the old credential, so the sessions that still hold it
    # have to go. An admin resetting their OWN password here keeps the session
    # doing it — same rule as POST /auth/password.
    sessions_ended = 0
    if changed_password:
        if user_id == current["id"]:
            sessions_ended = sessions.delete_other_sessions(user_id, keep_token)
        else:
            sessions_ended = sessions.delete_sessions_for_user(user_id)
    return {"status": "success", "sessions_ended": sessions_ended,
            "revision": revision}


@router.delete("/users/{user_id}")
def delete_user_route(
    user_id: str,
    current: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if current["id"] == user_id:
        raise HTTPException(status_code=400,
                            detail="You cannot delete your own account")
    with keyed_lock("users_admin_guard", "global"):
        target = users.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="User not found")
        # Never delete the last admin.
        if target.get("role") == users.ROLE_ADMIN:
            admins = [u for u in users.list_users() if u.get("role") == users.ROLE_ADMIN]
            if len(admins) <= 1:
                raise HTTPException(status_code=400,
                                    detail="The last admin cannot be deleted")
        users.delete_user(user_id)
    sessions.delete_sessions_for_user(user_id)
    return {"status": "success"}
