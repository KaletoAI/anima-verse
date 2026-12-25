import type { AuthUser, WorldMap } from './types';

/**
 * The session is gone (401) — NOT a server that cannot be reached.
 *
 * The two used to be one generic `Error`, and every caller that catches
 * broadly (the worldmap poll) reported the expired session as "backend
 * unreachable": a red dot over a running server. `floorplan.ts` tells them
 * apart the same way, by status.
 */
export class AuthError extends Error {
  constructor() {
    super('not signed in');
    this.name = 'AuthError';
  }
}

async function json<T>(res: Response): Promise<T> {
  // Announced to the whole app, once per failing call: `hudPage.tsx` listens and
  // brings the title screen's login form up. Same event name the shared
  // package fires (`@anima/player-ui` api.ts), so ONE listener covers the
  // HUD's own calls as well.
  if (res.status === 401) {
    window.dispatchEvent(new CustomEvent('auth:required'));
    throw new AuthError();
  }
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

/** `world` = the active world's name (storage dir basename); the server
 *  sends it to a signed-in caller only, so it is absent on the login path. */
export async function authStatus(): Promise<{ authenticated: boolean; user?: AuthUser; world?: string }> {
  return json(await fetch('/auth/status'));
}

/** One open plan of the player's avatar (`GET /play/intents`). `when` and the
 *  order come from the server, which owns the game calendar; `description` is
 *  empty for a plan someone else owns (a surprise must stay one). */
export interface PlayIntent {
  id: string;
  title: string;
  owner: string;
  own: boolean;
  source: string;
  priority: number;
  when: string;
  sort_key: number | null;
  description: string;
}

export async function getPlayIntents(): Promise<{ avatar: string; intents: PlayIntent[] }> {
  return json(await fetch('/play/intents'));
}

export async function login(username: string, password: string, remember: boolean): Promise<AuthUser> {
  const res = await fetch('/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, remember }),
  });
  // Console/diagnostics only — the title screen shows its own translated line
  // (the raw text of a proxy error page would be neither).
  if (!res.ok) throw new Error(`login failed (HTTP ${res.status})`);
  const data = await res.json();
  return data.user as AuthUser;
}

/** The player's map. `all` asks for the UNFILTERED view (contract § A12) — it
 *  is the admin switch of the game menu and answers 403 for anybody else, so
 *  callers must only pass it for role `admin`. */
export async function getWorldMap(all = false): Promise<WorldMap> {
  return json<WorldMap>(await fetch(all ? '/play/worldmap?all=1' : '/play/worldmap'));
}

/** Error of a game call that carries the server's own reason. `message` is the
 *  server's `detail.message` where there is one — that text is written FOR the
 *  player and belongs in a toast unchanged. */
export class ApiError extends Error {
  status: number;
  /** machine-readable reason of the server (`party_follower`, `block_enter`, …) */
  reason: string;
  /** The point the server considers the LAST VALID one, when the refusal
   *  carries it (`POST /play/pos`). The caller snaps the figure back onto it —
   *  a refusal that left the two views disagreeing would be worse than the
   *  refusal itself. `null` whenever the server sent none. */
  pos: { x: number; z: number } | null;
  /** The location that point belongs to, '' for the open world. */
  locationId: string;
  constructor(status: number, message: string, reason = '',
              pos: { x: number; z: number } | null = null, locationId = '') {
    super(message);
    this.status = status;
    this.reason = reason;
    this.pos = pos;
    this.locationId = locationId;
  }
}

/** The refusal of a game call, read the way the server writes it: a `detail`
 *  object with `reason` + `message` is text FOR the player, a `detail` object
 *  without `message` (e.g. `/play/enter-room` 409 `{reason: "not_in_location",
 *  location_id}`) or a plain string detail is technical and only ever reaches
 *  the console. Callers tell the two apart by `reason` / `message`. */
async function refusal(res: Response): Promise<ApiError> {
  let detail: unknown = null;
  try {
    const body = await res.json();
    detail = (body && typeof body === 'object' && 'detail' in body) ? body.detail : body;
  } catch { /* error without a body — status alone has to do */ }
  const obj = detail && typeof detail === 'object' ? detail as Record<string, unknown> : null;
  const message = typeof detail === 'string' ? detail
    : typeof obj?.message === 'string' ? obj.message
      : `HTTP ${res.status}`;
  const raw = obj?.pos;
  const pos = raw && typeof raw === 'object'
    && typeof (raw as Record<string, unknown>).x === 'number'
    && typeof (raw as Record<string, unknown>).z === 'number'
    ? { x: (raw as { x: number }).x, z: (raw as { z: number }).z } : null;
  return new ApiError(res.status, message,
    typeof obj?.reason === 'string' ? obj.reason : '', pos,
    typeof obj?.location_id === 'string' ? obj.location_id : '');
}

/** The answer of `GET /account/characters`: which characters this account may
 *  take over. The server has already narrowed the list twice — to the ones
 *  whose template carries `playable_avatar`, and (for a non-admin) to the
 *  account's `allowed_characters` — so the client shows it as it comes. */
export interface PlayableCharacters {
  characters: string[];
  /** the one the account controls right now, `''` when none is set */
  active_character: string;
  /** the one a fresh login starts on — not shown, but part of the answer */
  default_character: string;
}

/** The characters the player may take over (`GET /account/characters`).
 *  Read when the game menu opens, not polled: the set changes with the
 *  world's cast, not with the frame. */
export async function listPlayableCharacters(): Promise<PlayableCharacters> {
  return json<PlayableCharacters>(await fetch('/account/characters'));
}

/** The answer of `POST /account/switch-character`. */
export interface SwitchedCharacter {
  status: string;
  /** who the account controlled before — that character turns autonomous again */
  previous_character: string;
  active_character: string;
}

/**
 * Take over another character (`POST /account/switch-character`).
 *
 * Throws an `ApiError` carrying the SERVER's reason for every refusal it
 * writes for this call — no access (403), not an avatar (400), unknown (404).
 * That text names the character and the rule, so the caller shows it as it is
 * instead of guessing from the status code.
 *
 * The caller reloads the page afterwards: avatar, role and the whole known-
 * places view of the running world belong to the character that was left.
 */
export async function switchCharacter(name: string): Promise<SwitchedCharacter> {
  const res = await fetch('/account/switch-character', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ character_name: name }),
  });
  if (res.status === 401) {
    window.dispatchEvent(new CustomEvent('auth:required'));
    throw new AuthError();
  }
  if (!res.ok) throw await refusal(res);
  return res.json() as Promise<SwitchedCharacter>;
}

/** Release control without ending the authenticated session. */
export async function releaseCharacter(): Promise<SwitchedCharacter> {
  const res = await fetch('/account/release-character', { method: 'POST' });
  return json<SwitchedCharacter>(res);
}

// --- Spoken lines (E4-T6) ----------------------------------------------------

/** Does this world speak at all (`GET /tts/status` → `enabled`, i.e.
 *  `config.tts.enabled`)? Asked ONCE when the HUD mounts. `false` on any
 *  failure: a client that cannot reach the status must stay silent rather than
 *  fire a render request per line into nothing. */
export async function ttsStatus(): Promise<boolean> {
  try {
    const res = await fetch('/tts/status');
    if (!res.ok) return false;
    const data = await res.json();
    return !!data?.enabled;
  } catch {
    return false;
  }
}

/**
 * Render one spoken line and return the URL of the audio, or `''` when there is
 * nothing to play. Never throws — a world without a voice is a world one can
 * still play in, so every failure (TTS off, backend down, no speakable text
 * after the server's cleanup) is the same empty string.
 *
 * `characterName` picks the VOICE: the server looks the character's TTS config
 * up itself (`app/routes/tts.py`) — but only when `user_id` is non-empty as
 * well (`if user_id and character_name` there), so leaving it out would give
 * every character the world's default voice. It is the logged-in user, the same
 * identity `mountHud` already carries.
 */
export async function ttsSpeak(text: string, characterName: string,
                               userId: string): Promise<string> {
  try {
    const res = await fetch('/tts/speak', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, user_id: userId, character_name: characterName }),
    });
    if (!res.ok) return '';
    const data = await res.json();
    return typeof data?.audio_url === 'string' ? data.audio_url : '';
  } catch {
    return '';
  }
}

// The world's time of day has NO fetch of its own any more: the worldmap
// payload carries the rendered world clock (`game_time`, § A11) on the poll
// that runs every 3 s regardless, and the scene takes the sun's hour from
// there. One source, and no client ever parses a game stamp.

/** Travel remains server-authoritative: preserve its refusal text for the HUD. */
/** Starts the avatar's journey; false when the server answered without one (`journey: null`, e.g. already there). */
export async function travelTo(targetId: string): Promise<boolean> {
  const res = await fetch('/play/travel', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target_id: targetId }) });
  if (!res.ok) throw await refusal(res);
  const body = await res.json().catch(() => null) as { journey?: unknown } | null;
  return !!body?.journey;
}

export async function cancelTravel(): Promise<void> {
  const res = await fetch('/play/travel/cancel', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: '{}' });
  if (!res.ok) throw await refusal(res);
}
