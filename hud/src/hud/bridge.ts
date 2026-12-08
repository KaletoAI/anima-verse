/**
 * Versioned, JSON-compatible boundary shared by browser and native hosts.
 *
 * Scene-owned game state travels to the HUD; HUD_OWNED_FIELDS (written by
 * Hud.tsx) travel back. Each endpoint publishes only changes to its own fields
 * and rejects writes to the other endpoint's fields, preventing snapshot echoes
 * from overwriting the independent writer. HudUiState belongs entirely to the
 * HUD, including input ownership and the performance measurement switch.
 *
 * gameActions travel HUD -> scene, uiActions scene -> HUD. Speech requests
 * await a correlated completion, pacing voiceover like the in-process path.
 */
import type { PropActionResult, PropActionSource, PropActionTarget } from '@anima/player-ui/propActions';
import * as bus from './bus';
import type { HudGameState, HudUiState, HudBoot, HudGameActions, HudUiActions, HudRect } from './bus';
import type { MinimapState } from '../game/minimap';
import type { PerfStats } from '../game/perfstats';
import { onPropActionChanged, notifyPropActionChanged, setPropActionPreparation, setPropActionHost, publishHostedPropActions } from '@anima/player-ui/propActions';

/** Protocol history — both hosts must speak the SAME number, a message with
 *  another `v` is dropped with a warning (no negotiation, no fallback reader):
 *  - v1: the first wire (native spike S4).
 *  - v2 (Task 26d): game action `applyGraphicsPrefs(prefs: GraphicsPrefs)`,
 *    the menu's Graphics tab. No other message changed shape.
 *  - v3: exact semantic prop-action commands and mutation invalidation.
 *  - v4 (Task 65): clientCache, clearClientCache and speech/speech-done completion. */
// Task 79 adds an optional graphics argument field; older stored prefs still use auto.
// No new action or message kind, so this remains v4.
// Task 87 adds opt-in text: native uses it only after textInput=true in a HUD patch.
// Older pages omit the flag and keep CEF key input; older hosts ignore the extra field.
// Task 93 adds a scene -> HUD ui name; no existing payload changes, so this remains v4.
// Task 9 (items-in-world) adds scene-owned itemMenu and game action names; no existing payload changes, so this remains v4.
// Task 10 (items-in-world) adds scene -> HUD ui action openItemReader; no existing payload changes, so this remains v4.
export const HUD_BRIDGE_VERSION = 4;
type V = typeof HUD_BRIDGE_VERSION;
export type ToHud =
  | { v: V; kind: 'text'; value: string }
  | { v: V; kind: 'state'; patch: Partial<HudGameState> }
  | { v: V; kind: 'speech-done'; request_id: string }
  | { v: V; kind: 'minimap'; value: MinimapState | null }
  | { v: V; kind: 'perf'; value: PerfStats | null }
  | { v: V; kind: 'boot'; value: HudBoot }
  | { v: V; kind: 'prop-actions-changed'; request_id?: string; result?: PropActionResult; source?: PropActionSource }
  | { v: V; kind: 'prop-action-prepared'; request_id: string; error?: string }
  | { v: V; kind: 'ui'; name: keyof HudUiActions; args: unknown[] };
export type FromHud =
  | { v: V; kind: 'speech'; request_id: string; url: string }
  | { v: V; kind: 'state'; patch: Partial<HudGameState> }
  | { v: V; kind: 'action'; name: keyof HudGameActions; args: unknown[] }
  | { v: V; kind: 'prop-actions-changed'; request_id?: string; result?: PropActionResult; source?: PropActionSource }
  | { v: V; kind: 'prop-action-prepare'; request_id: string; target?: PropActionTarget }
  | { v: V; kind: 'hud'; patch: Partial<HudUiState> & { textInput?: boolean } };
export interface BridgeTransport {
  send(msg: ToHud | FromHud): void;
  onMessage(fn: (msg: unknown) => void): () => void;
}
const gameNames = ['avatarChanging', 'pairFacing', 'travelRequest', 'infoAction', 'closeInfo', 'closeOpenView', 'pickPropAction', 'pickRoomPose', 'closePlaceMenu', 'pickItemAction', 'closeItemMenu', 'respondPropAction', 'cancelPropAction', 'clearSelection', 'setVolumes', 'speak', 'stopSpeech', 'markResume', 'zoomTo', 'sayBubble',
  'enterEmbodied', 'takeControl', 'exitEmbodied', 'rideElevator', 'rideStairs',
  'enterLocation', 'backToTitle', 'setShowAll', 'applyAudioPrefs', 'applyScatterPrefs',
  'applyGraphicsPrefs', 'clearClientCache', 'setChatBox'] as const satisfies readonly (keyof HudGameActions)[];
const uiNames = ['openChat', 'openScreenshotPhoto', 'openItemReader', 'toast', 'propReason', 'toggleMenu', 'closeMenu'] as const satisfies readonly (keyof HudUiActions)[];
function reject(msg: unknown): void { console.warn('[hud bridge] Dropped invalid message', msg); }
function valid(msg: unknown): msg is ToHud | FromHud {
  return !!msg && typeof msg === 'object' && 'v' in msg && msg.v === HUD_BRIDGE_VERSION && 'kind' in msg;
}
/** Only declared commands are callable; inherited object properties never are. */
function invoke(actions: HudGameActions | HudUiActions, names: readonly string[], name: string, args: unknown[]): boolean {
  if (!names.includes(name) || !Array.isArray(args)) return false;
  const fn = (actions as Record<string, ((...args: unknown[]) => unknown) | undefined>)[name];
  if (fn) void Promise.resolve(fn(...args)).catch(error => console.warn('[hud bridge] Action failed', error));
  return true;
}
/** Install senders without losing handlers when a transport is disconnected. */
function senders<T extends object>(actions: T, names: readonly (keyof T)[], send: (name: keyof T, args: unknown[]) => void): () => void {
  const cleanups = names.map(name => {
    const previous = actions[name];
    const sender = ((...args: unknown[]) => { send(name, args); }) as T[keyof T];
    actions[name] = sender;
    return () => { if (actions[name] === sender) actions[name] = previous; };
  });
  return () => cleanups.forEach(fn => fn());
}
const gameFields = Object.keys(bus.getGameState()) as (keyof HudGameState)[];
const hudFields = new Set<keyof HudGameState>(bus.HUD_OWNED_FIELDS);
const sceneFields = gameFields.filter(key => !hudFields.has(key));

/** Cache serialized fields before sending: synchronous transports may re-enter
 *  this subscriber when the peer applies a patch from its own writer. */
function statePublisher(t: BridgeTransport, fields: readonly (keyof HudGameState)[]): (force?: boolean) => void {
  const previous = new Map<keyof HudGameState, string | undefined>();
  return (force = false) => {
    const state = bus.getGameState();
    const patch: Partial<HudGameState> = {};
    for (const key of fields) {
      const value = JSON.stringify(state[key]);
      if (force || !previous.has(key) || previous.get(key) !== value) {
        Object.assign(patch, { [key]: state[key] });
        previous.set(key, value);
      }
    }
    if (Object.keys(patch).length) t.send({ v: HUD_BRIDGE_VERSION, kind: 'state', patch });
  };
}

/** Drop unauthorized keys independently, preserving legitimate keys in a mixed
 *  patch. One warning per patch identifies all rejected fields. */
function receiveState(patch: Partial<HudGameState>, fields: readonly (keyof HudGameState)[]): void {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) {
    reject(patch);
    return;
  }
  const allowed = new Set<string>(fields);
  const accepted: Partial<HudGameState> = {};
  const dropped: string[] = [];
  for (const key of Object.keys(patch)) {
    if (allowed.has(key)) Object.assign(accepted, { [key]: patch[key as keyof HudGameState] });
    else dropped.push(key);
  }
  if (dropped.length) console.warn('[hud bridge] Dropped state fields not owned by sender', dropped);
  if (Object.keys(accepted).length) bus.setGameState(accepted);
}

let speechSerial = 0;
/** Keyboard ownership also covers selects and checkboxes; only these fields accept text. */
function acceptsHudText(target: Element | null): boolean {
  if (target instanceof HTMLInputElement) {
    return !target.disabled && !target.readOnly && ['text', 'search', 'email', 'url', 'tel', 'password', 'number'].includes(target.type);
  }
  if (target instanceof HTMLTextAreaElement) return !target.disabled && !target.readOnly;
  return !!(target as HTMLElement | null)?.isContentEditable;
}

/** gdCEF confuses printable character codes with Windows virtual keys. Native
 *  sends text separately while typing; normal editing keys still go to CEF. */
function insertHudText(value: string): void {
  const target = document.activeElement;
  const field = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement;
  if (!target || !acceptsHudText(target)) return;
  try {
    if (document.execCommand?.('insertText', false, value)) return;
  } catch { /* Some embedded browsers expose the command but cannot execute it. */ }
  if (!field) return;
  const start = target.selectionStart, end = target.selectionEnd;
  // React's own value tracker must see a browser edit, not an assignment through its instance setter.
  const prototype = target instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
  if (!setter) return;
  const from = start ?? target.value.length, to = end ?? from;
  setter.call(target, target.value.slice(0, from) + value + target.value.slice(to));
  if (start !== null && end !== null) target.setSelectionRange(from + value.length, from + value.length);
  target.dispatchEvent(new Event('input', { bubbles: true }));
}

/** HUD endpoint: local writers publish independently of incoming scene state. */
export function connectHudSide(t: BridgeTransport): () => void {
  setPropActionHost(true);
  const publishPropSnapshot = () => publishHostedPropActions(bus.getGameState().propActionSnapshot);
  const offPropSnapshot = bus.subscribeGameState(publishPropSnapshot);
  publishPropSnapshot();
  const restore = senders(bus.gameActions, gameNames, (name, args) => t.send({ v: HUD_BRIDGE_VERSION, kind: 'action', name, args }));
  const speechSession = `${Date.now()}:${Math.random().toString(36).slice(2)}`;
  const pendingSpeech = new Map<string, { resolve: () => void; timer: number }>();
  const finishSpeech = (request_id: string) => {
    const pending = pendingSpeech.get(request_id);
    if (!pending) return;
    pendingSpeech.delete(request_id); window.clearTimeout(pending.timer); pending.resolve();
  };
  const previousSpeak = bus.gameActions.speak;
  const speak = (url: string) => new Promise<void>(resolve => {
    const request_id = `speech:${speechSession}:${++speechSerial}`;
    // A lost host/acknowledgement must not wedge the voiceover driver forever.
    const timer = window.setTimeout(() => finishSpeech(request_id), 300_000);
    pendingSpeech.set(request_id, { resolve, timer });
    try { t.send({ v: HUD_BRIDGE_VERSION, kind: 'speech', request_id, url }); }
    catch { finishSpeech(request_id); }
  });
  bus.gameActions.speak = speak;
  const previousStop = bus.gameActions.stopSpeech;
  const stopSpeech = () => {
    try { previousStop?.(); }
    finally { for (const id of pendingSpeech.keys()) finishSpeech(id); }
  };
  bus.gameActions.stopSpeech = stopSpeech;
  const pendingPreparations = new Map<string, {
    resolve: () => void; reject: (error: Error) => void; timer: number;
  }>();
  const offPreparation = setPropActionPreparation((request_id, target) => new Promise<void>((resolve, rejectPreparation) => {
    const timer = window.setTimeout(() => {
      pendingPreparations.delete(request_id);
      rejectPreparation(new Error('Prop action preparation timed out'));
    }, 10_000);
    pendingPreparations.set(request_id, { resolve, reject: rejectPreparation, timer });
    try { t.send({ v: HUD_BRIDGE_VERSION, kind: 'prop-action-prepare', request_id, ...(target ? { target } : {}) }); }
    catch (error) {
      window.clearTimeout(timer);
      pendingPreparations.delete(request_id);
      rejectPreparation(error);
    }
  }));
  let receivingPropActionChange = false;
  const offPropActionChange = onPropActionChanged((request_id, result, source) => {
    if (!receivingPropActionChange) t.send({ v: HUD_BRIDGE_VERSION, kind: 'prop-actions-changed', ...(request_id === undefined ? {} : { request_id }), result, source });
  });
  const publishState = statePublisher(t, bus.HUD_OWNED_FIELDS);
  let previousUi = '';
  const publish = (force = false) => {
    const patch = { ...bus.getHudUiState(), textInput: typeof document !== 'undefined' && acceptsHudText(document.activeElement) };
    const next = JSON.stringify(patch);
    if (force || next !== previousUi) {
      previousUi = next;
      t.send({ v: HUD_BRIDGE_VERSION, kind: 'hud', patch });
    }
  };
  let firstMessage = true;
  const off = t.onMessage(msg => {
    if (!valid(msg)) return reject(msg);
    // The host may attach only on iframe load, after our initial publications.
    // Repeat ownership once on its first message, never on every scene update.
    if (firstMessage) {
      firstMessage = false;
      publish(true);
      publishState(true);
    }
    switch (msg.kind) {
      case 'text':
        if (typeof msg.value !== 'string') { reject(msg); break; }
        insertHudText(msg.value); break;
      case 'speech-done':
        if (typeof msg.request_id !== 'string') { reject(msg); break; }
        finishSpeech(msg.request_id); break;
      case 'state': receiveState(msg.patch, sceneFields); break;
      case 'minimap': bus.setMinimap(msg.value); break;
      case 'perf': bus.setPerfStats(msg.value); break;
      case 'boot': bus.setBoot(msg.value); break;
      case 'ui': if (!invoke(bus.uiActions, uiNames, msg.name, msg.args)) reject(msg); break;
      case 'prop-action-prepared': {
        if (typeof msg.request_id !== 'string' || (msg.error !== undefined && typeof msg.error !== 'string')) {
          reject(msg); break;
        }
        const pending = pendingPreparations.get(msg.request_id);
        if (!pending) break;
        pendingPreparations.delete(msg.request_id);
        window.clearTimeout(pending.timer);
        if (msg.error !== undefined) pending.reject(new Error(msg.error));
        else pending.resolve();
        break;
      }
      case 'prop-actions-changed':
        if (msg.request_id !== undefined && typeof msg.request_id !== 'string') { reject(msg); break; }
        receivingPropActionChange = true;
        try { notifyPropActionChanged(msg.request_id, msg.result, msg.source); } finally { receivingPropActionChange = false; }
        break;
      default: reject(msg);
    }
  });
  const unsubscribe = bus.subscribeHudUiState(() => publish());
  const unsubscribeState = bus.subscribeGameState(() => publishState());
  // Moving between text fields and other controls may leave typing=true unchanged.
  const focusDocument = typeof document !== 'undefined' ? document : undefined;
  const publishFocus = () => publish();
  focusDocument?.addEventListener?.('focusin', publishFocus);
  focusDocument?.addEventListener?.('focusout', publishFocus);
  publish(); publishState();
  return () => {
    off(); offPreparation(); offPropActionChange(); offPropSnapshot(); setPropActionHost(false); unsubscribe(); unsubscribeState();
    focusDocument?.removeEventListener?.('focusin', publishFocus);
    focusDocument?.removeEventListener?.('focusout', publishFocus);
    for (const id of pendingSpeech.keys()) finishSpeech(id);
    if (bus.gameActions.speak === speak) bus.gameActions.speak = previousSpeak;
    if (bus.gameActions.stopSpeech === stopSpeech) bus.gameActions.stopSpeech = previousStop;
    restore();
    for (const pending of pendingPreparations.values()) {
      window.clearTimeout(pending.timer);
      pending.reject(new Error('HUD bridge disconnected during prop action preparation'));
    }
    pendingPreparations.clear();
  };
}
/** Scene endpoint: HUD patches update the local bus used by scene handlers. */
export function connectSceneSide(t: BridgeTransport): () => void {
  let connected = true;
  const restore = senders(bus.uiActions, uiNames, (name, args) => t.send({ v: HUD_BRIDGE_VERSION, kind: 'ui', name, args }));
  let receivingPropActionChange = false;
  const offPropActionChange = onPropActionChanged((request_id, result, source) => {
    if (!receivingPropActionChange) t.send({ v: HUD_BRIDGE_VERSION, kind: 'prop-actions-changed', ...(request_id === undefined ? {} : { request_id }), result, source });
  });
  const off = t.onMessage(msg => {
    if (!valid(msg)) return reject(msg);
    switch (msg.kind) {
      case 'speech':
        if (typeof msg.request_id !== 'string' || typeof msg.url !== 'string') { reject(msg); break; }
        void (async () => {
          try { await bus.gameActions.speak?.(msg.url); }
          catch { /* Failed lines are skipped just like the in-process voiceover. */ }
          finally { if (connected) t.send({ v: HUD_BRIDGE_VERSION, kind: 'speech-done', request_id: msg.request_id }); }
        })();
        break;
      case 'state': receiveState(msg.patch, bus.HUD_OWNED_FIELDS); break;
      case 'action': if (!invoke(bus.gameActions, gameNames, msg.name, msg.args)) reject(msg); break;
      case 'hud': bus.setHudUiState(msg.patch); break;
      case 'prop-action-prepare':
        if (typeof msg.request_id !== 'string') { reject(msg); break; }
        void (async () => {
          try {
            const prepare = bus.gameActions.preparePropAction;
            if (!prepare) throw new Error('Prop action preparation unavailable');
            await prepare(msg.request_id, msg.target);
            t.send({ v: HUD_BRIDGE_VERSION, kind: 'prop-action-prepared', request_id: msg.request_id });
          } catch (error) {
            t.send({ v: HUD_BRIDGE_VERSION, kind: 'prop-action-prepared', request_id: msg.request_id,
              error: error instanceof Error ? error.message : String(error) });
          }
        })();
        break;
      case 'prop-actions-changed':
        if (msg.request_id !== undefined && typeof msg.request_id !== 'string') { reject(msg); break; }
        receivingPropActionChange = true;
        try { notifyPropActionChanged(msg.request_id, msg.result, msg.source); } finally { receivingPropActionChange = false; }
        break;
      default: reject(msg);
    }
  });
  const publishState = statePublisher(t, sceneFields);
  const stores = [
    [bus.subscribeGameState, () => publishState()],
    [bus.subscribeMinimap, () => t.send({ v: HUD_BRIDGE_VERSION, kind: 'minimap', value: bus.getMinimap() })],
    [bus.subscribePerfStats, () => t.send({ v: HUD_BRIDGE_VERSION, kind: 'perf', value: bus.getPerfStats() })],
    [bus.subscribeBoot, () => t.send({ v: HUD_BRIDGE_VERSION, kind: 'boot', value: bus.getBoot() })],
  ] as const;
  const unsubscribes = stores.map(([subscribe, publish]) => { const unsubscribe = subscribe(publish); publish(); return unsubscribe; });
  return () => { connected = false; off(); offPropActionChange(); unsubscribes.forEach(fn => fn()); restore(); };
}
/** Pin both origin and source; other same-origin frames are not this peer. */
export function postMessageTransport(target: Window, origin: string): BridgeTransport {
  return {
    send: msg => target.postMessage(msg, origin),
    onMessage: fn => {
      const listener = (e: MessageEvent) => { if (e.source === target && e.origin === origin) fn(e.data); };
      window.addEventListener('message', listener);
      return () => window.removeEventListener('message', listener);
    },
  };
}
/** The page runs inside the native client (gdCEF) rather than a browser — the
 *  `?bridge=gdcef` the native host loads the HUD with. One rule for the page
 *  bootstrap (transport, storage mirror) and for the settings that differ per
 *  host (the Graphics tab's anti-aliasing levels). */
export function isNativeHud(search: string = location.search): boolean {
  return new URLSearchParams(search).get('bridge') === 'gdcef';
}
/** What gdCEF (the native client's Chromium) installs on `window` when the page's
 *  V8 context is created: `godotMethods.<name>(data)` calls the Godot method
 *  registered under that name, `godotEvents.on(event, fn)` receives the host's
 *  `js_emit(event, data)`. There is no `off`, hence the own listener set below. */
export interface GdcefHost {
  godotMethods?: Record<string, ((data: string) => unknown) | undefined>;
  godotEvents?: { on(event: string, fn: (data: unknown) => void): void };
}
/** Native host over gdCEF's JS binding: ONE JSON string per message in each
 *  direction on the channel `hud_bridge` (same protocol as postMessage — a string
 *  survives gdCEF's Variant/V8 conversion untouched, an object would not:
 *  Godot turns integral floats into ints and drops undefined). The binding is
 *  resolved at use, not at creation, so a page script never races it. */
export function gdcefTransport(host: GdcefHost = window as unknown as GdcefHost, channel = 'hud_bridge'): BridgeTransport {
  const listeners = new Set<(msg: unknown) => void>();
  let attached = false;
  let warned = false;
  let tries = 0;
  const attach = () => {
    if (attached || !listeners.size) return;
    if (!host.godotEvents) {
      // Not installed (yet): look again for up to 10 s while somebody listens.
      if (tries++ < 200) setTimeout(attach, 50);
      return;
    }
    attached = true;
    host.godotEvents.on(channel, data => {
      let msg: unknown = data;
      if (typeof data === 'string') {
        try { msg = JSON.parse(data); } catch { msg = data; }   // invalid JSON reaches the validator and is rejected there
      }
      for (const fn of [...listeners]) fn(msg);
    });
  };
  return {
    send: msg => {
      const method = host.godotMethods?.[channel];
      if (method) { method(JSON.stringify(msg)); return; }
      if (!warned) { warned = true; console.warn('[hud bridge] gdCEF binding missing: window.godotMethods is not installed'); }
    },
    onMessage: fn => {
      listeners.add(fn);
      attach();
      return () => { listeners.delete(fn); };
    },
  };
}
/** JSON cloning gives tests independent snapshots, like a real wire transport. */
export function loopbackPair(): [BridgeTransport, BridgeTransport] {
  const listeners = [new Set<(msg: unknown) => void>(), new Set<(msg: unknown) => void>()];
  return [0, 1].map(i => ({
    send: (msg: ToHud | FromHud) => { for (const fn of listeners[1 - i]) fn(JSON.parse(JSON.stringify(msg))); },
    onMessage: (fn: (msg: unknown) => void) => { listeners[i].add(fn); return () => { listeners[i].delete(fn); }; },
  })) as [BridgeTransport, BridgeTransport];
}
/** Keep independent surfaces: merging overlapping boxes can swallow canvas gaps. */
export function mergeRects(rects: HudRect[]): HudRect[] { return rects.map(rect => ({ ...rect })); }
export function pointInRects(rects: HudRect[], x: number, y: number): boolean {
  return rects.some(r => x >= r.x && y >= r.y && x < r.x + r.w && y < r.y + r.h);
}
