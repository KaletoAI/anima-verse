/**
 * The in-game menu of the 3D client (plan-3d-game stage 4, task 4).
 *
 * It is a dropdown panel of the top bar, not a modal: the world keeps running behind it
 * — this is a living world, and a menu that stops it would be lying. So it
 * uses the same dropdown, chrome and pointer rules as Self/Others and can stay
 * open while one walks around.
 *
 * WHAT IS IN HERE AND WHAT IS NOT. Everything on this screen is a LOCAL
 * setting of this browser (`game/prefs.ts`): how loud this machine is, and
 * whether it speaks. World settings — the travel pace above all — are not
 * here on purpose; they belong to the world and are changed by an
 * administrator in the admin settings. The hint line under "Session" says so
 * instead of quietly leaving the player to search.
 *
 * PRESENTATIONAL: it owns no SETTING. `Hud.tsx` holds the prefs, applies the
 * volumes to the audio engine and writes `localStorage` — see `setPrefs` there
 * for the contract between the sliders (live) and the switches (stored for the
 * drivers of tasks 5/6). The `useState`s in here hold no setting either: the
 * TEXT of the three distance fields while they are being typed, which is a
 * keyboard and not a setting (nothing leaves this file until it is a valid
 * triple), and the list of playable characters, which belongs to the SERVER
 * and is only read here.
 *
 * TWO TABS (Task 26d): "General" holds everything that is not a matter of
 * the graphics card — audio, the display switches of the HUD, administration,
 * character, session — and "Graphics" holds what decides how much this machine
 * draws: anti-aliasing, shadows and the scatter detail distances. "Display"
 * stays in General as a whole: the minimap, the performance readout and the
 * chat opacity are HUD surfaces, none of them changes what the GPU renders.
 * The open tab is view state of this component, not a setting — the menu
 * opens on General every time.
 *
 * THE ONE ACTION ON THIS SCREEN is the character switch: the client is built
 * for ONE avatar per session, so taking over another one goes the path that
 * already exists — resume marker (`markResume` in `releaseAvatar.ts`), then
 * `location.reload()`. No in-place rebuild, and nothing is lost: the world
 * comes back without the title gate.
 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ConfirmDialog, useI18n } from '@anima/player-ui';
import { gameActions, getGameState, subscribeGameState } from './bus';
import { isNativeHud } from './bridge';
import { listPlayableCharacters } from '../api';
import { releaseAvatar, takeOverCharacter } from './releaseAvatar';
import { browserAntialias, CACHE_SIZES_GB, checkScatterPrefs, DEFAULT_SCATTER_PREFS,
  effectiveRenderScale, renderScaleOf, RENDER_SCALES,
  pickBrowserAntiAliasing, SCATTER_PREF_MAX_M, SCATTER_PREF_MIN_M } from '../game/prefs';
import { CHAT_ALPHA_MIN } from './chatPanel';
import type { AntiAliasing, CacheGb, GraphicsPrefs, LightLevel, Prefs, RainLevel, ScatterPrefs,
  TtsMode } from '../game/prefs';

/** Binary units match the cache's limit and retain small entry sizes. */
function cacheSize(bytes: number): string {
  const unit = bytes >= 1073741824 ? 'GiB' : bytes >= 1048576 ? 'MiB' : bytes >= 1024 ? 'KiB' : 'B';
  const divisor = { GiB: 1073741824, MiB: 1048576, KiB: 1024, B: 1 }[unit];
  return `${Number((bytes / divisor).toFixed(2))} ${unit}`;
}

/** The two tabs of the menu, in order. */
type MenuTab = 'general' | 'graphics';

/** The prefs fields that are a volume — the sliders below are one per entry,
 *  in this order (master first, it multiplies onto the other three). */
type VolumeField = 'master' | 'music' | 'ambient' | 'tts';

export interface GameMenuProps {
  prefs: Prefs;
  /** merge, store and (for volumes) apply — `Hud.tsx` owns all three steps */
  onChange: (patch: Partial<Prefs>) => void;
  /** the performance readout is shown (Stage 5). NOT part of `Prefs`: that
   *  object and its storage key are the AUDIO settings, this is a view one. */
  perfOn: boolean;
  onPerfChange: (on: boolean) => void;
  /** the minimap is shown in the embodied mode (Stage 5). A view setting like
   *  `perfOn`, with its own storage key — see `Hud.tsx`. */
  minimapOn: boolean;
  onMinimapChange: (on: boolean) => void;
  /** how solid the chat window is drawn over the world, 0..1. A view setting
   *  with its own storage key like the two above — `Hud.tsx` owns the store,
   *  and the value reaches the panel as a CSS custom property, never as
   *  `opacity` (that would fade the transcript text with the background). */
  chatAlpha: number;
  onChatAlphaChange: (v: number) => void;
  /** the three scatter detail distances of this browser (per-object scatter
   *  LOD). A view setting with its own storage key, like the two above — see
   *  `Hud.tsx`, which owns the store and the action into the running world. */
  scatterPrefs: ScatterPrefs;
  /** take an ORDERED triple: the fields below only report what passed
   *  `checkScatterPrefs`, and a refused one stays in the field with a hint
   *  under it instead of reaching the world. */
  onScatterChange: (prefs: ScatterPrefs) => void;
  /** anti-aliasing and shadows of this machine (Task 26d). Like the scatter
   *  distances: `Hud.tsx` owns the store and the action into the scene. */
  graphicsPrefs: GraphicsPrefs;
  onGraphicsChange: (prefs: GraphicsPrefs) => void;
  /** the signed-in account may see the unfiltered map (Stage 5) — the entry
   *  below exists only for one, and the server refuses the view for anybody
   *  else anyway */
  isAdmin: boolean;
  /** the knowledge filter is currently switched off for this browser */
  showAll: boolean;
  /** store the switch and apply it — `Hud.tsx` hands it to the scene, which
   *  switches the view in the running world */
  onShowAllChange: (on: boolean) => void;
  /** sign out and go back to the title screen (the native client owns the flow) */
  onBackToTitle: () => void;
  /** an admin spectator: the map is unfogged anyway, so the "Show all
   *  locations" switch is not offered */
  spectatingAdmin?: boolean;
  /** opened by the spectator's "Choose character": the character list is
   *  scrolled into view instead of the volume sliders at the top */
  jumpToCharacters?: boolean;
}

/** One share, as a percentage. The stored value is 0..1; percent is what a
 *  player can read and compare, so the slider works in whole percent and the
 *  number next to it is the same value, not a second rounding.
 *  `minPercent` is for the settings that have a FLOOR: a volume may be zero
 *  (that is silence, a perfectly good setting), a window's opacity may not —
 *  a chat one cannot read is not a setting but a lost panel. */
function Slider({ label, value, onPick, minPercent = 0 }: {
  label: string; value: number; onPick: (v: number) => void; minPercent?: number;
}) {
  const percent = Math.round(value * 100);
  return (
    <label className="hud-menu-slider">
      <span className="hud-menu-label">{label}</span>
      <span className="hud-menu-value">{percent}%</span>
      <input type="range" min={minPercent} max={100} step={1} value={percent}
        onChange={(e) => onPick(Number(e.target.value) / 100)} />
    </label>
  );
}

/** A switch with two or three positions. Buttons rather than a `<select>`:
 *  every option is visible at once, and the whole menu stays operable with one
 *  click per decision. */
function Choice<T extends string | boolean | number>({ label, value, options, onPick }: {
  label: string;
  value: T;
  options: ReadonlyArray<{ value: T; label: string }>;
  onPick: (v: T) => void;
}) {
  return (
    <div className="hud-menu-row">
      <span className="hud-menu-label">{label}</span>
      <div className="hud-menu-seg" role="group" aria-label={label}>
        {options.map((o) => (
          <button key={String(o.value)} type="button" aria-pressed={o.value === value}
            className={o.value === value ? 'on' : ''}
            onClick={() => onPick(o.value)}>
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** One distance of the scatter LOD, in metres. A number input rather than a
 *  slider: three distances that have to CLIMB are typed and compared, not
 *  dragged, and the browser's own stepper is the whole control this needs. */
function Metres({ label, value, onType }: {
  label: string; value: string; onType: (v: string) => void;
}) {
  return (
    <label className="hud-menu-row">
      <span className="hud-menu-label">{label}</span>
      <input className="hud-menu-num" type="number" inputMode="numeric"
        min={SCATTER_PREF_MIN_M} max={SCATTER_PREF_MAX_M} step={5}
        value={value} onChange={(e) => onType(e.target.value)} />
    </label>
  );
}

export function GameMenu({ prefs, onChange, perfOn, onPerfChange,
                           minimapOn, onMinimapChange,
                           chatAlpha, onChatAlphaChange,
                           scatterPrefs, onScatterChange,
                           graphicsPrefs, onGraphicsChange,
                           isAdmin, showAll, onShowAllChange,
                           onBackToTitle, spectatingAdmin = false,
                           jumpToCharacters = false }: GameMenuProps) {
  const { t } = useI18n();
  /** the Character section, for `jumpToCharacters` */
  const charactersRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (jumpToCharacters) charactersRef.current?.scrollIntoView({ block: 'start' });
  }, [jumpToCharacters]);
  const { clientCache } = useSyncExternalStore(subscribeGameState, getGameState);
  const [tab, setTab] = useState<MenuTab>('general');
  /** The native client draws with Godot, which takes 2× and 4× MSAA at
   *  runtime; the browser's WebGL knows only on/off, fixed at context
   *  creation. So the same setting is offered as two different choices. */
  const native = isNativeHud();
  // The CEF page covers the window; browser output keeps the engine's DPR cap.
  const [outputSize, setOutputSize] = useState(() => [window.innerWidth, window.innerHeight, window.devicePixelRatio]);
  useEffect(() => {
    const resize = () => setOutputSize([window.innerWidth, window.innerHeight, window.devicePixelRatio]);
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  const dpr = native ? outputSize[2] : Math.min(outputSize[2], 2);
  const scale = effectiveRenderScale(graphicsPrefs.renderScale, outputSize[0] * dpr, outputSize[1] * dpr);
  const resolutionHint = (graphicsPrefs.renderScale === 'auto'
    ? t('Auto: {percent} % · {width} × {height}')
    : t('{percent} % · {width} × {height}'))
    .replace('{percent}', String(Math.round(scale * 100)))
    .replace('{width}', String(Math.round(outputSize[0] * dpr * scale)))
    .replace('{height}', String(Math.round(outputSize[1] * dpr * scale)));

  /**
   * THE ONE PIECE OF STATE IN THIS FILE, and it is not a setting: the three
   * distance fields hold TEXT while they are being typed. A field one has
   * cleared to type a new number is empty, not 0, and the intermediate "4" of
   * a "45" is not a distance either — so what is stored is what the player
   * has typed, and only a triple that passes `checkScatterPrefs` is handed up.
   * The stored settings still live in `Hud.tsx` like every other one here.
   */
  const [draft, setDraft] = useState(() => ({
    near: String(scatterPrefs.scatterNearM),
    far: String(scatterPrefs.scatterFarM),
    cull: String(scatterPrefs.scatterCullM),
  }));
  /** why the last typing was NOT taken (`''` = it was) — the hint under the
   *  fields, and the reason a refused triple leaves the world alone */
  const [scatterError, setScatterError] = useState<'' | 'number' | 'order'>('');
  /** An empty field is NOT a zero: `Number('')` is 0, which would sail through
   *  the check as a legal (if clamped) distance and re-draw the world while
   *  somebody is still typing. NaN is what "no number here" means. */
  const metres = (raw: string): number => (raw.trim() === '' ? NaN : Number(raw));
  const typeDistance = (patch: Partial<typeof draft>) => {
    const next = { ...draft, ...patch };
    setDraft(next);
    const checked = checkScatterPrefs(metres(next.near), metres(next.far),
                                      metres(next.cull));
    setScatterError(checked.ok ? '' : checked.error);
    // Applied AS TYPED, without an OK button — the world behind the menu is
    // the preview, and a distance one cannot see the effect of is a distance
    // nobody can set sensibly.
    if (checked.ok) onScatterChange(checked.prefs);
  };
  const resetDistances = () => {
    setDraft({
      near: String(DEFAULT_SCATTER_PREFS.scatterNearM),
      far: String(DEFAULT_SCATTER_PREFS.scatterFarM),
      cull: String(DEFAULT_SCATTER_PREFS.scatterCullM),
    });
    setScatterError('');
    onScatterChange({ ...DEFAULT_SCATTER_PREFS });
  };

  /**
   * The playable characters of this account, read ONCE when the menu opens —
   * `Hud.tsx` mounts this component with the panel, so mounting IS opening.
   * `null` means the answer is still on its way, which is not the same as an
   * empty list: one waits, the other says there is nobody to take over.
   */
  const [chars, setChars] = useState<string[] | null>(null);
  /** the character the account controls right now (server's word, not ours) */
  const [activeChar, setActiveChar] = useState('');
  /** the character being taken over — locks every row while the server answers */
  const [switching, setSwitching] = useState('');
  const [confirmRelease, setConfirmRelease] = useState(false);
  /** the server's own refusal text, shown unchanged; `''` = nothing wrong */
  const [charError, setCharError] = useState('');

  useEffect(() => {
    let live = true;
    listPlayableCharacters().then((r) => {
      if (!live) return;
      setChars(r.characters || []);
      setActiveChar(r.active_character || '');
    }).catch((e: unknown) => {
      if (!live) return;
      // An empty list plus the reason: the section says what it knows instead
      // of spinning forever. A 401 has already asked for a login of its own.
      setChars([]);
      setCharError(e instanceof Error ? e.message : String(e));
    });
    return () => { live = false; };
  }, []);

  const takeOver = async (name: string) => {
    setSwitching(name);
    setCharError('');
    try {
      await takeOverCharacter(name);
      // No `setSwitching('')` on this path: the page is going away, and
      // unlocking the rows would only invite a second click into the reload.
    } catch (e: unknown) {
      setCharError(e instanceof Error ? e.message : String(e));
      setSwitching('');
    }
  };

  const release = async () => {
    setConfirmRelease(false);
    setSwitching('release');
    setCharError('');
    try {
      await releaseAvatar();
    } catch (e: unknown) {
      setCharError(e instanceof Error ? e.message : String(e));
      setSwitching('');
    }
  };

  const volumes: Array<{ field: VolumeField; label: string }> = [
    { field: 'master', label: t('Master') },
    { field: 'music', label: t('Music') },
    { field: 'ambient', label: t('Ambience') },
    { field: 'tts', label: t('Voices') },
  ];
  const onOff: ReadonlyArray<{ value: boolean; label: string }> = [
    { value: true, label: t('On') },
    { value: false, label: t('Off') },
  ];
  // Labels without t(): "2×" and "4×" read the same in every language.
  const aaLevels: ReadonlyArray<{ value: AntiAliasing; label: string }> = [
    { value: 'off', label: t('Off') },
    { value: '2x', label: '2×' },
    { value: '4x', label: '4×' },
  ];
  const lightLevels: ReadonlyArray<{ value: LightLevel; label: string }> = [
    { value: 'low', label: t('Low') },
    { value: 'medium', label: t('Medium') },
    { value: 'high', label: t('High') },
  ];
  const cacheSizes: ReadonlyArray<{ value: CacheGb; label: string }> = CACHE_SIZES_GB.map(
    (gb) => ({ value: gb, label: `${gb} GiB` }));
  const rainLevels: ReadonlyArray<{ value: RainLevel; label: string }> = [
    { value: 'off', label: t('Off') },
    { value: 'simple', label: t('Simple') },
    { value: 'full', label: t('Full') },
  ];
  const tabs: ReadonlyArray<{ value: MenuTab; label: string }> = [
    { value: 'general', label: t('General') },
    { value: 'graphics', label: t('Graphics') },
  ];
  const ttsModes: Array<{ value: TtsMode; label: string }> = [
    { value: 'auto', label: t('Auto') },
    { value: 'on', label: t('On') },
    { value: 'off', label: t('Off') },
  ];

  // The scatter detail distances — Graphics tab, unchanged since they moved
  // there. Not a switch but a budget: they say how much of the ground cover
  // this machine draws, and they are the first thing to turn down on a weak
  // one.
  const detailDistances = (
    <section className="hud-menu-section">
      <h3 className="hud-menu-head">{t('Detail distances')}</h3>
      <Metres label={t('Full detail up to (m)')} value={draft.near}
        onType={(v) => typeDistance({ near: v })} />
      <Metres label={t('Low detail up to (m)')} value={draft.far}
        onType={(v) => typeDistance({ far: v })} />
      <Metres label={t('Not drawn beyond (m)')} value={draft.cull}
        onType={(v) => typeDistance({ cull: v })} />
      {scatterError === 'number' && (
        <p className="hud-menu-warn">
          {t('Each of the three fields needs a number of metres.')}
        </p>
      )}
      {scatterError === 'order' && (
        <p className="hud-menu-warn">
          {t('The three distances have to climb: full detail, then low detail, then hidden.')}
        </p>
      )}
      <p className="hud-menu-hint">
        {t('How far away trees, bushes and grass drop to the cheap model and where they stop being drawn. Lower distances buy frame rate.')}
      </p>
      <button type="button" className="hud-menu-btn" onClick={resetDistances}>
        {t('Reset detail distances')}
      </button>
    </section>
  );

  // The tab bar is the same segmented switch as the settings below — every
  // position visible, the active one lit — with the tab roles on top, so a
  // screen reader announces it as what it is.
  const tabBar = (
    <div className="hud-menu-seg hud-menu-tabs" role="tablist" aria-label={t('Menu')}>
      {tabs.map((o) => (
        <button key={o.value} type="button" role="tab" aria-selected={o.value === tab}
          className={o.value === tab ? 'on' : ''}
          onClick={() => setTab(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );

  if (tab === 'graphics') {
    return (
      <>
        {tabBar}
        <section className="hud-menu-section">
          <h3 className="hud-menu-head">{t('Picture quality')}</h3>
          {native ? (
            <Choice label={t('Anti-aliasing')} value={graphicsPrefs.antiAliasing}
              options={aaLevels}
              onPick={(v) => onGraphicsChange({ ...graphicsPrefs, antiAliasing: v })} />
          ) : (
            <Choice label={t('Anti-aliasing')} value={browserAntialias(graphicsPrefs)}
              options={onOff}
              onPick={(v) => onGraphicsChange({ ...graphicsPrefs,
                antiAliasing: pickBrowserAntiAliasing(v, graphicsPrefs.antiAliasing) })} />
          )}
          <p className="hud-menu-hint">
            {t('Smooths the jagged edges of buildings and figures. Higher levels cost frame rate.')}
            {!native && <> {t('Takes effect after reloading the page.')}</>}
          </p>
          <label className="hud-menu-row">
            <span className="hud-menu-label">{t('Render resolution')}</span>
            <select aria-label={t('Render resolution')} value={String(graphicsPrefs.renderScale)}
              onChange={(e) => onGraphicsChange({ ...graphicsPrefs,
                renderScale: renderScaleOf(e.target.value === 'auto' ? 'auto' : Number(e.target.value)) })}>
              {RENDER_SCALES.map((value) => (
                <option key={value} value={String(value)}>{value === 'auto' ? t('Auto') : `${Math.round(value * 100)} %`}</option>
              ))}
            </select>
          </label>
          <p className="hud-menu-hint" aria-live="polite">{resolutionHint}</p>
          <Choice label={t('Shadows')} value={graphicsPrefs.shadows} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, shadows: v })} />
          <p className="hud-menu-hint">
            {t('The shadows the sun casts. Switching them off buys frame rate.')}
          </p>
          <Choice label={t('Water & mirrors')} value={graphicsPrefs.waterMirrors} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, waterMirrors: v })} />
          <p className="hud-menu-hint">{t('Saves water effects and mirror reflection passes.')}</p>
          <Choice label={t('Lamp light')} value={graphicsPrefs.lampLights} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, lampLights: v })} />
          <p className="hud-menu-hint">{t('Saves local lamp lighting and glow effects.')}</p>
          <Choice label={t('Lights')} value={graphicsPrefs.lightLevel} options={lightLevels}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, lightLevel: v })} />
          <p className="hud-menu-hint">{t('How many lamps may light at once where a world sets a light budget: low 6, medium 16, high 32.')}</p>
          <Choice label={t('Rain')} value={graphicsPrefs.rainLevel} options={rainLevels}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, rainLevel: v })} />
          <p className="hud-menu-hint">{t('Where a world has weather: off keeps only the wet streets, simple draws half the drops and the lamp reflections, full adds splashes and screen-space reflections.')}</p>
          <Choice label={t('Moving scenery')} value={graphicsPrefs.movingScenery} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, movingScenery: v })} />
          <p className="hud-menu-hint">{t('Screens change their pictures, holograms turn, fans and lanterns move, steam rises. Off: everything stands still.')}</p>
          <Choice label={t('Fog & horizon')} value={graphicsPrefs.fogHorizon} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, fogHorizon: v })} />
          <p className="hud-menu-hint">{t('Saves distance haze, distant mountain scenery and the cloudy sky.')}</p>
          <Choice label={t('Cloth physics')} value={graphicsPrefs.clothPhysics} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, clothPhysics: v })} />
          <p className="hud-menu-hint">{t('Real-time cloth movement for skirts, dresses and capes.')}</p>
          <Choice label={t('Vegetation shadows')} value={graphicsPrefs.vegetationShadows} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, vegetationShadows: v })} />
          <p className="hud-menu-hint">{t('Trees and bushes cast sun shadows. Needs Shadows on.')}</p>
          <Choice label={t('Ambient shading')} value={graphicsPrefs.ambientShading} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, ambientShading: v })} />
          <p className="hud-menu-hint">{t('Soft contact shading under trees, at walls and in terrain folds.')}</p>
          <Choice label={t('Ground detail')} value={graphicsPrefs.groundDetail} options={onOff}
            onPick={(v) => onGraphicsChange({ ...graphicsPrefs, groundDetail: v })} />
          <p className="hud-menu-hint">{t('Rock on steep slopes, surface relief and large-scale colour variation of the ground.')}</p>
        </section>
        {detailDistances}
        {clientCache !== null && (
          <section className="hud-menu-section">
            <h3 className="hud-menu-head">{t('Local cache')}</h3>
            <p className="hud-menu-hint" aria-live="polite">
              {t('{size} of {limit} used · {entries} entries')
                .replace('{size}', cacheSize(clientCache.bytes))
                .replace('{limit}', cacheSize(clientCache.limitBytes))
                .replace('{entries}', String(clientCache.entries))}
            </p>
            <Choice label={t('Cache size')} value={graphicsPrefs.cacheGb} options={cacheSizes}
              onPick={(v) => onGraphicsChange({ ...graphicsPrefs, cacheGb: v })} />
            <p className="hud-menu-hint">
              {t('How much disk space the cache may use. When it is full, what was not used for longest goes first.')}
            </p>
            <button type="button" className="hud-menu-btn" onClick={() => gameActions.clearClientCache?.()}>
              {t('Clear cache')}
            </button>
            <p className="hud-menu-hint">
              {t('Models, animations and terrain this computer keeps between starts. Clearing takes effect at the next start; the readout shows zero immediately.')}
            </p>
          </section>
        )}
      </>
    );
  }

  return (
    <>
      {tabBar}
      <section className="hud-menu-section">
        <h3 className="hud-menu-head">{t('Audio')}</h3>
        {volumes.map((v) => (
          <Slider key={v.field} label={v.label} value={prefs[v.field]}
            onPick={(n) => onChange({ [v.field]: n } as Partial<Prefs>)} />
        ))}
        <Choice label={t('Music')} value={prefs.musicOn} options={onOff}
          onPick={(v) => onChange({ musicOn: v })} />
        <Choice label={t('Ambience')} value={prefs.ambientOn} options={onOff}
          onPick={(v) => onChange({ ambientOn: v })} />
        <Choice label={t('Voices')} value={prefs.ttsOn} options={ttsModes}
          onPick={(v) => onChange({ ttsOn: v })} />
        <p className="hud-menu-hint">
          {t('Voices follow the server in auto mode. These settings are kept in this browser only.')}
        </p>
      </section>

      <section className="hud-menu-section">
        <h3 className="hud-menu-head">{t('Display')}</h3>
        <Choice label={t('Minimap')} value={minimapOn} options={onOff}
          onPick={onMinimapChange} />
        <p className="hud-menu-hint">
          {t('The ground within sight in the top right corner, north up, with your position and heading. Only while you are in the world.')}
        </p>
        <Choice label={t('Performance readout')} value={perfOn} options={onOff}
          onPick={onPerfChange} />
        <p className="hud-menu-hint">
          {t('Frame rate, draw calls and how many models stand on the full or the low resolution.')}
        </p>
        {/* The chat window's own surface. It is a SHARE, not a switch, which
            is why it is a slider and not one of the pills above: how much of
            the world one wants to keep seeing behind the transcript is a
            matter of degree, and the panel behind this menu is the preview. */}
        <Slider label={t('Chat opacity')} value={chatAlpha}
          minPercent={Math.round(CHAT_ALPHA_MIN * 100)}
          onPick={onChatAlphaChange} />
        <p className="hud-menu-hint">
          {t('How solid the chat window is drawn over the world. Lower values let the scene show through the transcript.')}
        </p>
      </section>

      {/* The one entry that is not a player setting: it lifts the knowledge filter
          for an administrator, which is a different VIEW of the world and not
          a matter of taste. Hence its own section. It takes effect at once —
          the scene adds and removes the places of the other view in the running
          world, so there is nothing to warn about. */}
      {isAdmin && !spectatingAdmin && (
        <section className="hud-menu-section">
          <h3 className="hud-menu-head">{t('Administration')}</h3>
          <Choice label={t('Show all locations (admin)')} value={showAll} options={onOff}
            onPick={onShowAllChange} />
          <p className="hud-menu-hint">
            {t('Shows the whole map, including places your character has not discovered yet. Takes effect at once.')}
          </p>
        </section>
      )}

      {/* Who the player IS. Not a setting of this browser but a change to the
          account, which is why it sits next to "Session" rather than among the
          sliders: one click here hands the old character back to the agent
          loop and loads the world for the new one. */}
      <section className="hud-menu-section" ref={charactersRef}>
        <h3 className="hud-menu-head">{t('Character')}</h3>
        {activeChar && <button type="button" className="player-chip" disabled={switching !== ''}
          onClick={() => setConfirmRelease(true)}>{t('Release avatar')}</button>}
        <ConfirmDialog open={confirmRelease} title={t('Release avatar')}
          message={t('Your avatar leaves the map; you stay signed in.')}
          confirmLabel={t('Release avatar')} onClose={() => setConfirmRelease(false)}
          onConfirm={() => { if (!switching) void release(); }} />
        {chars === null && (
          <p className="hud-menu-hint">{t('Loading…')}</p>
        )}
        {chars !== null && chars.length === 0 && (
          <p className="hud-menu-hint">{t('No playable characters available.')}</p>
        )}
        {(chars || []).map((name) => (
          <div key={name} className="hud-menu-row">
            <span className="hud-menu-label">{name}</span>
            {name === activeChar ? (
              // The one being played is a statement, not an offer — switching
              // to oneself would reload the world for nothing.
              <span className="hud-menu-value">{t('Playing')}</span>
            ) : (
              <div className="hud-menu-seg">
                <button type="button" disabled={switching !== ''}
                  onClick={() => { void takeOver(name); }}>
                  {switching === name ? t('Switching…') : t('Take over')}
                </button>
              </div>
            )}
          </div>
        ))}
        {charError !== '' && (
          <p className="hud-menu-warn">{charError}</p>
        )}
        <p className="hud-menu-hint">
          {t('Take over another character. The one you leave becomes autonomous again; the world reloads.')}
        </p>
      </section>

      <section className="hud-menu-section">
        <h3 className="hud-menu-head">{t('Session')}</h3>
        <p className="hud-menu-hint">
          {t('The travel pace belongs to the world — an administrator sets it in the admin settings.')}
        </p>
        <button type="button" className="hud-menu-btn" onClick={onBackToTitle}>
          {t('Back to title')}
        </button>
      </section>
    </>
  );
}
