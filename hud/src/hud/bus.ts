import type { ScreenshotPhoto } from '@anima/player-ui';
/**
 * The ONE channel between the vanilla Three.js app and the React HUD island
 * (plan-3d-game stage 3, task 1).
 *
 * Two directions, both explicit:
 * - vanilla -> React: `setGameState` publishes a fresh immutable snapshot,
 *   React reads it with `useSyncExternalStore(subscribeGameState, getGameState)`.
 * - React -> vanilla: `gameActions` holds handlers `main.ts` registers (zoom,
 *   enter/exit embodied); `uiActions` holds React handlers the vanilla side
 *   calls (e.g. a key press opening the chat).
 *
 * Deliberately dependency-free: no React import here, so scene code may import
 * it without pulling the HUD bundle in. Game state has two writers, each
 * owning a disjoint set of fields: `main.ts` with its mode helper
 * `game/embody.ts` (mode, selection, talk target, elevator, stairs) and
 * `Hud.tsx` (what the `/play/scene` poll
 * says: `movementLocked` + `partyLeader` (E3-T3), `groundRoomId`,
 * `floorRoomIds` and the two lock maps of task C2).
 */
import type { PropActionSnapshot } from '@anima/player-ui/propActions';
import type { BootState, bootReport } from '../game/boot';
import type { ElevatorState } from '../game/elevator';
import type { MinimapState } from '../game/minimap';
import type { PerfStats } from '../game/perfstats';
import type { GraphicsPrefs, Prefs, ScatterPrefs } from '../game/prefs';
import type { StairPrompt } from '../game/stairs';
import type { InfoPanelData } from '../game/infoPanel';
import type { MapCharacter, PlaceOffer, PropActionTarget } from '../types';
import type { PropActionConsent } from '@anima/player-ui/propActions';
import type { ChannelReadout } from '@anima/scene-render';
import type { ChannelReadoutState } from '../game/channelReadouts';

export type GameMode = 'overview' | 'embodied';

export interface HudGameState {
  /** null for hosts without a persistent client cache (the browser). */
  clientCache: { bytes: number; limitBytes: number; entries: number } | null;
  propActionSnapshot: PropActionSnapshot | null;
  clock: string;
  connection: 'ok' | 'lost';
  info: InfoPanelData | null;
  openView: string | null;
  /** The room the camera is zoomed into (native client, spectator mode): the
   *  open location and the room under the camera target; `roomId` "" = the
   *  open location as a whole (no room under the target). null = nothing open.
   *  The admin spectator's chat listens there (`/play/spectate/scene`). */
  focusRoom: { locationId: string; roomId: string } | null;
  placeMenu: { x: number; y: number; offer: PlaceOffer } | null;
  itemMenu: { x: number; y: number; item: { item_id: string; unit?: number; name: string; quantity: number; actions: { id: string; label: string; source?: string }[] } } | null;
  mode: GameMode;
  /** selected figure (worldmap snapshot, refreshed on every poll) or null */
  selected: { char: MapCharacter; isAvatar: boolean } | null;
  /** NPC currently in talk range (embodied mode) with its measured distance in
   *  world metres, or null. The distance is what decides against the other
   *  three offers — see `stairs` below. */
  talkTarget: { name: string; dist: number } | null;
  /** avatar cannot move on its own (party follower) — HUD hint, server enforces */
  movementLocked: boolean;
  /** name of the party leader while `movementLocked` is set, else empty */
  partyLeader: string;
  /** Id of the ground room of the avatar's CURRENT location, from the
   *  `/play/scene` room list (`is_ground`) — empty while no payload has
   *  arrived. The ground is a room with an id but no geometry, so the room
   *  walk cannot find it by distance; it reads the id here instead of knowing
   *  the server's reserved constant. */
  groundRoomId: string;
  /** The CORRIDOR room of each storey of the avatar's current location
   *  (§ A13b), storey as a string key -> room id: `{ "-1": "…", "0": "…" }`.
   *  Filled from the same `/play/scene` room list (`is_floor` + `level`), and
   *  for the same reason as `groundRoomId`: a corridor is the complement of a
   *  storey's rooms and therefore has no shape the room walk could find it by.
   *  Empty until the first payload arrives. */
  floorRoomIds: Record<string, string>;
  /** Rooms of the CURRENT location the server refuses this avatar, id -> its
   *  localized reason (`/play/scene → rooms[].enterable === false`, task C1).
   *  A key exists exactly for what is locked. The scene code binds it by id
   *  at render/interaction time — it is per avatar and per moment, so it never
   *  goes into a cached scene payload (§ 3 decision 2). */
  lockedRooms: Record<string, string>;
  /** The location `lockedRooms` was answered for. A room id is unique only
   *  WITHIN its location — two places may name a room alike — so a lock may
   *  only ever be bound to the rooms of THIS location. Published
   *  together with the map, never derived from another poll, or the two could
   *  disagree for a moment and paint a lock onto a stranger's door. */
  lockedLoc: string;
  /** Neighbour LOCATIONS entering would be refused for, id -> reason (the
   *  `neighbors` block of the same poll). Only the places the server counts as
   *  neighbours of the avatar's own can appear here — which is exactly the
   *  range in which a locked way has to be visible before one walks to it. */
  lockedLocations: Record<string, string>;
  /** elevator the avatar is standing at (embodied mode), or null. Whether it
   *  is the offer F answers is decided by DISTANCE, not by rank — see
   *  `stairs` below. */
  elevator: ElevatorState | null;
  /** the storey choice is unfolded (F opens and closes it, Esc closes it) */
  elevatorOpen: boolean;
  /** flight of stairs the avatar is standing at (embodied mode), or null. Like
   *  the lift this is one storey change on foot, but there is nothing to
   *  choose: a flight leads exactly one storey up or down, so the offer IS the
   *  button.
   *
   *  THESE FOUR OFFERS COMPETE BY DISTANCE (bug round 2026-08-30). All four
   *  may stand at once; `game/offers.nearestOffer` picks the ONE the bottom
   *  row shows and the F key answers — the nearest one measured, since the
   *  reaches differ in size (2.5 m to talk, 1.5 m to a landing). Both the HUD
   *  and the key handler call that one function on this very state, so the
   *  chip can never name something else than the key does. */
  stairs: StairPrompt | null;
  /** adjacent location the avatar could enter (standing near a boundary
   *  opening, or next to a location without authored openings) — the
   *  "Enter" offer of Stage 3, with its measured distance. A LOCKED
   *  neighbour is deliberately not published here: it shows no chip, so it
   *  must not be able to win the key either (main.ts answers it with the
   *  server's refusal when nothing else stands). */
  enterOffer: { name: string; dist: number } | null;
}

/** Hud.tsx is the single writer of these fields; the scene owns the rest. */
export const HUD_OWNED_FIELDS = ['movementLocked','partyLeader','groundRoomId','floorRoomIds','lockedRooms','lockedLoc','lockedLocations'] as const satisfies readonly (keyof HudGameState)[];

/** Actions the React side calls INTO the vanilla app; main.ts registers them. */
export interface HudGameActions {
  /** Suspend avatar writers before changing the server identity. */
  avatarChanging?: (changing: boolean) => void;
  pairFacing?: (phase: 'begin' | 'keep' | 'rollback', requestId: string, partner: string) => void;
  /** The travel request is sent ('begin': the server owns the avatar's motion from now on, no position report may
   *  cancel the new journey) or was refused ('refused': the input is the player's again) — plan E6 decision 9. */
  travelRequest?: (phase: 'begin' | 'refused') => void;
  infoAction?: (id: string, kind: 'zoom' | 'lookInside' | 'closeView') => void;
  closeInfo?: () => void;
  closeOpenView?: () => void;
  /** `consent` (pair actions): "ask" the partner first, or "react" — start at once.
   *  `members`: the people picked for a group action (`partner` unset then). */
  pickPropAction?: (actionId: string, target: PropActionTarget, revision: string, partner?: string,
                    consent?: PropActionConsent, members?: string[]) => void | Promise<void>;
  pickRoomPose?: (placeId: string, poseKey: string) => void | Promise<void>;
  closePlaceMenu?: () => void;
  /** `unit`: which piece of a stack the menu was opened on (§ A21). */
  pickItemAction?: (itemId: string, actionId: string, unit?: number) => void;
  closeItemMenu?: () => void;
  respondPropAction?: (executionId: string, accept: boolean) => void | Promise<void>;
  cancelPropAction?: (executionId: string) => void | Promise<void>;
  /** Internal awaited host barrier, not an invokable HUD game command. */
  preparePropAction?: (requestId: string, target?: import('@anima/player-ui/propActions').PropActionTarget) => Promise<void>;
  setVolumes?: (prefs: Prefs) => void;
  speak?: (url: string) => void | Promise<void>;
  stopSpeech?: () => void;
  markResume?: () => void;
  clearSelection?: () => void;
  zoomTo?: (charName: string) => void;
  /** show a line as a speech bubble over that figure's head (stage 6). The
   *  HUD owns the transcript poll, the scene owns the figures — so this is
   *  the only way the two meet. Unknown names are dropped by the scene. */
  sayBubble?: (charName: string, text: string) => void;
  enterEmbodied?: () => void;
  /** take control of the avatar from anywhere: fly to its place, open that
   *  location's detail view and enter the embodied mode. The figure-less way
   *  in — a character inside a closed room is not drawn, the avatar included,
   *  so there is nothing to click on for the plaque. */
  takeControl?: () => void;
  exitEmbodied?: () => void;
  /** ride to that storey: enter its room on the server, then walk the figure
   *  to the holding point of the target storey */
  rideElevator?: (level: number) => void;
  /** take the flight the avatar is standing at: enter the room the far landing
   *  lies in on the server, then walk the figure up (or down) it. No argument
   *  — the offer already names the one destination. */
  rideStairs?: () => void;
  /** perform the offered location entry (the real server step + walk-in) */
  enterLocation?: () => void;
  /** sign out and return to the title screen — the game menu's "Back to
   *  title" (E4-T4). main.ts owns the flow (logout + reload), so the menu
   *  does not become a second shutdown path. */
  backToTitle?: () => void;
  /** the administrator flipped "show all locations" in the game menu. The
   *  switch changes which VIEW the client fetches, and main.ts applies it to
   *  the running world — the places of the other view are added and removed in
   *  place, so there is no reload and nothing is lost. */
  setShowAll?: (on: boolean) => void;
  /** the player changed an audio setting in the menu (E4-T4). The VOLUMES are
   *  already applied to the engine when this runs — this is for the switches
   *  (musicOn/ambientOn/ttsOn), which say what should play at all and are the
   *  business of the music/ambience/speech drivers (stage 4, tasks 5 + 6).
   *  Only CHANGES arrive here; the state at startup is read with `loadPrefs`. */
  applyAudioPrefs?: (prefs: Prefs) => void;
  /** the player changed a scatter detail distance in the menu (per-object
   *  scatter LOD, 2026-08-15). `main.ts` hands it to the ground, which re-bins
   *  the props at once instead of waiting for the next LOD tick. Only CHANGES
   *  arrive here; the state at startup the ground reads for itself, the same
   *  way the audio drivers read `loadPrefs`. */
  applyScatterPrefs?: (prefs: ScatterPrefs) => void;
  /** the player changed a graphics setting in the menu's Graphics tab (Task
   *  26d). The scene applies what it can at runtime — the shadows in both
   *  clients, the MSAA level in the native one — and the browser's
   *  anti-aliasing waits for the next page load, because WebGL fixes it at
   *  context creation. Only CHANGES arrive here; the state at startup the
   *  scene reads for itself (`loadGraphicsPrefs`), like the scatter. Added in
   *  bridge protocol v2. */
  applyGraphicsPrefs?: (prefs: GraphicsPrefs) => void;
  /** Clear persistent data at the next native start; publish zero immediately. */
  clearClientCache?: () => void;
  /** How much of the picture the chat window covers, as a rectangle in WINDOW
   *  coordinates, or null while it is closed. The scene answers it by aiming
   *  beside the panel instead of straight through it (`scene/viewShift.ts`):
   *  the chat is dragged to any size, and at a large one the avatar used to
   *  sit centred behind the transcript with its surroundings hidden. Only the
   *  HUD can measure this — the panel is React's, the camera is the scene's,
   *  so this is where the two meet. */
  setChatBox?: (box: { x: number; y: number; w: number; h: number } | null) => void;
}

/** React-side handlers the vanilla app calls (e.g. the F key opens the chat). */
export interface HudUiActions {
  openChat?: () => void;
  openScreenshotPhoto?: (shot: ScreenshotPhoto) => void;
  openItemReader?: (itemId: string) => void;
  /** show a short message to the player (Hud.tsx wires the package toast) —
   *  the vanilla side renders no text of its own (E3-T3). ``translate`` marks
   *  an ENGLISH source string that still needs the HUD's i18n (a finding of
   *  the scene composer, § 4.3); a server text is already localized and goes
   *  out as it is. */
  toast?: (msg: string, translate?: boolean, kind?: 'info' | 'error' | 'success') => void;
  /** a furniture refusal by its CODE (no_path, no_free_slot, ...): shown as the
   *  player's sentence of propActionReasons.ts; `text` is the server's own
   *  words for it (reason_text, already localized), shown as they are. */
  propReason?: (code: string, text?: string) => void;
  /** M opens and closes the game menu (E4-T4) */
  toggleMenu?: () => void;
  /** Esc closes the menu; the UI state decides whether it owns the key. */
  closeMenu?: () => void;
}

const state: HudGameState = {
  propActionSnapshot: null, clientCache: null, clock: '', connection: 'ok', info: null, openView: null, focusRoom: null, placeMenu: null, itemMenu: null,
  mode: 'overview', selected: null, talkTarget: null,
  movementLocked: false, partyLeader: '', groundRoomId: '', floorRoomIds: {},
  lockedRooms: {}, lockedLocations: {}, lockedLoc: '',
  elevator: null, elevatorOpen: false, stairs: null, enterOffer: null,
};
const listeners = new Set<() => void>();
let snapshot: HudGameState = { ...state };

export const gameActions: HudGameActions = {};
export const uiActions: HudUiActions = {};

export function setGameState(patch: Partial<HudGameState>): void {
  Object.assign(state, patch);
  snapshot = { ...state };
  for (const fn of listeners) fn();
}
/** For React's useSyncExternalStore: stable snapshot per change. */
export function getGameState(): HudGameState { return snapshot; }
export function subscribeGameState(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

// --- Performance readout (Stage 5, plan-3d-lod-und-betreten.md) ------------
//
// A SECOND store next to the game state, with its own listener set, because
// this one ticks several times a second: publishing it through `setGameState`
// would re-render the chat, the plaque and the panel buttons along with it — the
// display would cost more than what it measures.
//
// The switch travels the other way (React -> vanilla) in HudUiState.
// `main.ts` asks before it measures, so a hidden
// overlay costs nothing at all, not even the traversal.

let perf: PerfStats | null = null;
const perfListeners = new Set<() => void>();

/** main.ts publishes a fresh readout (null = nothing measured right now). */
export function setPerfStats(next: PerfStats | null): void {
  perf = next;
  for (const fn of perfListeners) fn();
}
export function getPerfStats(): PerfStats | null { return perf; }
export function subscribePerfStats(fn: () => void): () => void {
  perfListeners.add(fn);
  return () => { perfListeners.delete(fn); };
}

// --- Minimap (Stage 5, task 3) ---------------------------------------------
//
// A THIRD store, for the same reason the perf readout got the second one: this
// slice is republished up to four times a second while one walks, and pushing
// it through `setGameState` would re-render the chat, the plaque and the
// panel buttons with every step. Here it re-renders one canvas and nothing else.
//
// `main.ts` is the only writer and it publishes only on a real CHANGE (the
// avatar's metre position, the quantised yaw, the painted ground or the world
// frame) — so a subscriber can treat every notification as "redraw", and
// standing still costs nothing at all.

const emptyMinimap: MinimapState = {
  areas: [], relief: null, locations: [], avatar: null, yaw: 0, bounds: null,
};
let minimap: MinimapState = emptyMinimap;
const minimapListeners = new Set<() => void>();

/** main.ts publishes a fresh slice. Pass `null` for "nothing to show" (the
 *  overview mode), which is the initial state as well. */
export function setMinimap(next: MinimapState | null): void {
  minimap = next ?? emptyMinimap;
  for (const fn of minimapListeners) fn();
}
export function getMinimap(): MinimapState { return minimap; }
export function subscribeMinimap(fn: () => void): () => void {
  minimapListeners.add(fn);
  return () => { minimapListeners.delete(fn); };
}

// --- Channel readouts (live values, no UI yet) ------------------------------
//
// A store of its own like the perf readout: it ticks up to ten times a second while a channel is engaged, and the
// game state's listeners must not re-render for it. `NpcManager.tickSecondary` is the only writer (throttled by
// `game/channelReadouts.ts`); game logic reads `getChannelReadouts` / `channelReadoutFor`.

let channelReadouts: ChannelReadoutState | null = null;
const channelReadoutListeners = new Set<() => void>();

/** The scene publishes the engaged channels' readouts (null = none engaged; the final null after a release). */
export function setChannelReadouts(next: ChannelReadoutState | null): void {
  channelReadouts = next;
  for (const fn of channelReadoutListeners) fn();
}
export function getChannelReadouts(): ChannelReadoutState | null { return channelReadouts; }
export function subscribeChannelReadouts(fn: () => void): () => void {
  channelReadoutListeners.add(fn);
  return () => { channelReadoutListeners.delete(fn); };
}
/** The last published readout of `entering`'s part in `receiver`'s `channel`; null when it is not engaged. */
export function channelReadoutFor(receiver: string, channel: string, entering: string): ChannelReadout | null {
  return channelReadouts?.readouts.find((r) => r.receiver === receiver && r.channel === channel
    && r.entering === entering) ?? null;
}

/** Boot has its own snapshot because progress and measurements change independently
 *  of the running world. Only main.ts reads the scene's boot store. */
export interface HudBoot { state: BootState; report: ReturnType<typeof bootReport> | null }
let boot: HudBoot = { state: { percent: 0, label: 'world', note: null, stages: [] }, report: null };
const bootListeners = new Set<() => void>();
export function setBoot(next: HudBoot): void {
  boot = { ...next };
  for (const fn of bootListeners) fn();
}
export function getBoot(): HudBoot { return boot; }
export function subscribeBoot(fn: () => void): () => void {
  bootListeners.add(fn);
  return () => { bootListeners.delete(fn); };
}

/** Window CSS pixels; populated by the HUD once pointer routing needs them. */
export interface HudRect { x: number; y: number; w: number; h: number }
export interface HudUiState {
  menuOpen: boolean; typing: boolean; overlayOpen: boolean; perfOn: boolean; hitRects: HudRect[];
}
let hudUi: HudUiState = { menuOpen: false, typing: false, overlayOpen: false, perfOn: false, hitRects: [] };
const hudUiListeners = new Set<() => void>();
export function setHudUiState(patch: Partial<HudUiState>): void {
  hudUi = { ...hudUi, ...patch };
  for (const fn of hudUiListeners) fn();
}
export function getHudUiState(): HudUiState { return hudUi; }
export function subscribeHudUiState(fn: () => void): () => void {
  hudUiListeners.add(fn);
  return () => { hudUiListeners.delete(fn); };
}

/** Preserve keyboard ownership without asking the scene to inspect HUD DOM. */
export function keyForScene(ui: HudUiState): boolean { return !ui.typing && !ui.overlayOpen; }
export function escTarget(ui: HudUiState, elevatorOpen: boolean): 'ignore' | 'elevator' | 'menu' | 'mode' {
  if (!keyForScene(ui)) return 'ignore';
  if (elevatorOpen) return 'elevator';
  return ui.menuOpen ? 'menu' : 'mode';
}
