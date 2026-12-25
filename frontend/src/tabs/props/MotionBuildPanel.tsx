import { useEffect, useRef, useState } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost, apiPut } from '../../lib/api'
import { useUnsavedGuard } from '../../lib/useDraft'
import { ImagePicker } from './ImagePicker'
import { fileOf, locUrl } from './imagePicker'
import type { EffectSpec, HologramSpec, ScreenFrame, ScreenSpec } from './propTypes'

interface MotionStatus {
  screen: ScreenSpec
  hologram: HologramSpec
  effect: EffectSpec
  effects: string[]
  amounts: string[]
  built: '' | 'screen' | 'hologram' | 'effect'
  /** Prompts whose picture is not made yet. */
  waiting: number
  generating: boolean
  glyphs: string[]
  styles: string[]
  screen_modes: string[]
  transitions: string[]
  glitches: string[]
  dirs: string[]
  mounts: string[]
  hologram_modes: string[]
  limits: Record<'size_m' | 'interval_s' | 'speed_mps' | 'period_s' | 'length_m' | 'sag_m' | 'steam_size_m' | 'steam_height_m'
    | 'amplitude_deg' | 'sway_period_s', [number, number]>
    & { frames: number; ticker_text: number; prompt: number }
}

const NAMES: Record<string, string> = {
  slideshow: 'Slideshow', scroll: 'Scrolling picture', ticker: 'Ticker at the lower edge', flicker: 'Flicker',
  cut: 'Hard cut', fade: 'Crossfade', none: 'None', rare: 'Rare', often: 'Often',
  left: 'Left', right: 'Right', up: 'Up', down: 'Down', wall: 'Wall', floor: 'Floor', roof: 'Roof',
  tube: 'Neon tube', block: 'Block letters', turn: 'Turning', bob: 'Floating', still: 'Still',
  glyph: 'Symbol', text: 'Text', prop_id: 'Library prop', board: 'Text and symbols', image: 'Gallery picture', prompt: 'Generated picture',
  steam: 'Steam', cable: 'Cable', lanterns: 'Lanterns', bunting: 'Bunting', laundry: 'Laundry',
  light: 'Little', medium: 'Medium', heavy: 'Much',
}

/** What another effect starts with; the server fills in the rest. */
const NEW_EFFECT: Record<string, EffectSpec> = {
  steam: { effect: 'steam', size_m: 0.5, height_m: 2, amount: 'medium', color: '#cfd6da' },
  cable: { effect: 'cable', length_m: 6, sag_m: 0.4, amplitude_deg: 6, period_s: 3 },
  lanterns: { effect: 'lanterns', length_m: 6, sag_m: 0.4, colors: ['#ff4a2a'], amplitude_deg: 6, period_s: 3 },
  bunting: { effect: 'bunting', length_m: 6, sag_m: 0.4, colors: ['#d23b3b', '#e8c33a', '#2f7fd0'], amplitude_deg: 6, period_s: 3 },
  laundry: { effect: 'laundry', length_m: 6, sag_m: 0.4, colors: ['#d8d4cc', '#5b6f8a', '#9a4a46'], amplitude_deg: 6, period_s: 3 },
}
const TITLES = { screen: 'Screen', hologram: 'Hologram', effect: 'Steam / hanging string' }
const BUILD = { screen: 'Build the screen', hologram: 'Build the hologram', effect: 'Build the effect' }

type FrameKind = 'board' | 'image' | 'prompt'
const kindOf = (f: ScreenFrame): FrameKind => (f.image ? 'image' : f.prompt !== undefined ? 'prompt' : 'board')
const NEW_FRAME: Record<FrameKind, ScreenFrame> = {
  board: { text: 'NEW', glyphs: [], colors: ['#33d6ff'], back_color: '#05060a', style: 'tube' },
  image: { image: { location_id: '', file: '' } },
  prompt: { prompt: '' },
}

/** The location id of a gallery URL the picker answered. */
const placeOf = (url: string) => decodeURIComponent(/^\/world\/locations\/([^/]+)\/gallery\//.exec(url)?.[1] ?? '')

/** A screen, hologram or effect: the server builds the model at once; only pictures from a prompt need an image backend. */
export function MotionBuildPanel({ kind, base, reloadKey, prepareBase, onGenerating, onBuilt }: {
  kind: 'screen' | 'hologram' | 'effect'
  base: string
  reloadKey: number
  prepareBase: (label: string) => Promise<string | null>
  onGenerating: () => void
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const [status, setStatus] = useState<MotionStatus | null>(null)
  const [screen, setScreen] = useState<ScreenSpec | null>(null)
  const [holo, setHolo] = useState<HologramSpec | null>(null)
  const [effect, setEffect] = useState<EffectSpec | null>(null)
  const [props, setProps] = useState<Array<{ id: string; name?: string }>>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const edited = { screen, hologram: holo, effect }[kind]
  useUnsavedGuard(!!status && !!edited && JSON.stringify(edited) !== JSON.stringify(status[kind]))
  const alive = useRef(true)
  const touched = useRef(false)
  useEffect(() => {
    alive.current = true
    let cancelled = false
    void apiGet<MotionStatus>(`${base}/motion`).then(data => {
      if (cancelled) return
      setStatus(data)
      // A finished picture reloads the panel; what is being edited stays.
      if (!touched.current) { setScreen(data.screen); setHolo(data.hologram); setEffect(data.effect) }
    }).catch((e: Error) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true; alive.current = false }
  }, [base, reloadKey])
  const wantsProps = kind === 'hologram' && holo?.source.prop_id !== undefined
  useEffect(() => {
    if (!wantsProps) return
    let cancelled = false
    void apiGet<{ props?: Array<{ id: string; name?: string; tags?: string[]; has_model?: boolean }> }>('/world/props').then(data => {
      if (!cancelled) setProps((data.props || []).filter(p => p.has_model && !p.tags?.includes('motion')))
    }).catch(() => { if (!cancelled) setProps([]) })
    return () => { cancelled = true }
  }, [wantsProps])

  const title = t(TITLES[kind])
  if (!status || !screen || !holo || !effect) return <section>
    <div className="ga-form-section-label">{title}</div>
    {error && <p role="alert">{error}</p>}
  </section>

  const built = status.built === kind
  const patchScreen = (values: Partial<ScreenSpec>) => { touched.current = true; setScreen({ ...screen, ...values }) }
  const patchHolo = (values: Partial<HologramSpec>) => { touched.current = true; setHolo({ ...holo, ...values }) }
  const patchEffect = (values: Partial<EffectSpec>) => { touched.current = true; setEffect({ ...effect, ...values }) }
  const patchFrame = (i: number, values: ScreenFrame) =>
    patchScreen({ frames: screen.frames.map((f, k) => (k === i ? { ...f, ...values } : f)) })
  const setFrame = (i: number, frame: ScreenFrame) => patchScreen({ frames: screen.frames.map((f, k) => (k === i ? frame : f)) })
  const moveFrame = (i: number, by: number) => {
    const frames = [...screen.frames]
    ;[frames[i], frames[i + by]] = [frames[i + by], frames[i]]
    patchScreen({ frames })
  }
  const setMode = (mode: string) => patchScreen({
    mode,
    scroll: mode === 'scroll' ? screen.scroll ?? { dir: 'left', speed_mps: 0.4 } : undefined,
    ticker: mode === 'ticker' ? screen.ticker ?? { text: 'NEWS', color: '#ffd23f', back_color: '#0a0a0f', speed_mps: 0.6 } : undefined,
  })
  const run = async (work: () => Promise<void>) => {
    if (busy) return
    setBusy(true); setError('')
    try { await work() }
    catch (e) { if (alive.current) setError((e as Error).message) }
    finally { if (alive.current) setBusy(false) }
  }
  const build = () => run(async () => {
    const target = await prepareBase(t(BUILD[kind]))
    if (!target || !alive.current) return
    const saved = await apiPut<ScreenSpec | HologramSpec | EffectSpec>(`${target}/motion`,
      { kind, spec: { screen, hologram: holo, effect }[kind] })
    touched.current = false
    if (alive.current) {
      if (kind === 'screen') setScreen(saved as ScreenSpec)
      else if (kind === 'effect') setEffect(saved as EffectSpec)
      else setHolo(saved as HologramSpec)
      setStatus(await apiGet<MotionStatus>(`${target}/motion`))
    }
    await onBuilt()
  })
  const pictures = () => run(async () => {
    const answer = await apiPost<{ status: string }>(`${base}/motion/pictures`, {})
    if (answer.status !== 'generating') throw new Error(t('The pictures could not be started: media generation is off or this prop is busy.'))
    onGenerating()
  })
  const choice = (label: string, value: string, options: string[], onPick: (v: string) => void) => <Field label={t(label)}>
    <select className="ga-input" aria-label={t(label)} value={value} onChange={e => onPick(e.target.value)}>
      {options.map(id => <option key={id} value={id}>{t(NAMES[id] ?? id)}</option>)}
    </select>
  </Field>
  const number = (label: string, value: number, limits: [number, number], step: number, onPick: (v: number) => void) => <Field label={t(label)}>
    <input className="ga-input" type="number" aria-label={t(label)} min={limits[0]} max={limits[1]} step={step} value={value}
      onChange={e => { if (Number.isFinite(e.target.valueAsNumber)) onPick(e.target.valueAsNumber) }} />
  </Field>
  const colour = (label: string, value: string, onPick: (v: string) => void, nr = '') => <Field label={t(label) + nr}>
    <input type="color" aria-label={t(label) + nr} value={value} onChange={e => onPick(e.target.value)} />
  </Field>
  const size = (value: [number, number], onPick: (v: [number, number]) => void) => <>
    {number('Width (m)', value[0], status.limits.size_m, 0.1, v => onPick([v, value[1]]))}
    {number('Height (m)', value[1], status.limits.size_m, 0.1, v => onPick([value[0], v]))}
  </>
  const glyphs = (picked: string[], onPick: (id: string) => void) => <div className="ga-form-row" style={{ flexWrap: 'wrap', gap: 4 }}>
    {status.glyphs.map(id => <button key={id} type="button" aria-pressed={picked.includes(id)}
      className={`ga-btn ga-btn-sm${picked.includes(id) ? ' ga-btn-primary' : ''}`} onClick={() => onPick(id)}>{id.replace(/_/g, ' ')}</button>)}
  </div>
  const flag = (label: string, value: boolean, onPick: (v: boolean) => void) => <label>
    <input type="checkbox" checked={value} onChange={e => onPick(e.target.checked)} /> {t(label)}
  </label>

  const frame = (f: ScreenFrame, i: number) => {
    const what = kindOf(f)
    return <fieldset key={i} className="ga-atm-section">
      <legend>{t('Picture')} {i + 1}{' '}
        <button type="button" className="ga-btn ga-btn-xs" disabled={i === 0} aria-label={t('Move up')} onClick={() => moveFrame(i, -1)}>↑</button>{' '}
        <button type="button" className="ga-btn ga-btn-xs" disabled={i === screen.frames.length - 1} aria-label={t('Move down')}
          onClick={() => moveFrame(i, 1)}>↓</button>{' '}
        <button type="button" className="ga-btn ga-btn-xs" disabled={screen.frames.length === 1}
          onClick={() => patchScreen({ frames: screen.frames.filter((_, k) => k !== i) })}>{t('Remove')}</button></legend>
      <div className="prop-overview-short-fields">
        {choice('Shows', what, ['board', 'image', 'prompt'], v => setFrame(i, NEW_FRAME[v as FrameKind]))}
        {what === 'board' && <>
          {choice('Lettering', f.style ?? 'tube', status.styles, v => patchFrame(i, { style: v }))}
          {colour('Letter colour', f.colors?.[0] ?? '#ffffff', v => patchFrame(i, { colors: [v, ...(f.colors ?? []).slice(1)] }))}
          {colour('Background', f.back_color ?? '#05060a', v => patchFrame(i, { back_color: v }))}
        </>}
      </div>
      {what === 'board' && <>
        <Field label={t('Text')}><textarea className="ga-input" aria-label={t('Text')} rows={2} value={f.text ?? ''}
          onChange={e => patchFrame(i, { text: e.target.value })} /></Field>
        <details><summary>{t('Symbols and frame')} ({f.glyphs?.length ?? 0})</summary>
          {glyphs(f.glyphs ?? [], id => patchFrame(i, { glyphs: f.glyphs?.includes(id) ? f.glyphs.filter(g => g !== id) : [...(f.glyphs ?? []), id] }))}
        </details>
      </>}
      {what === 'image' && <ImagePicker placesOnly height={110} value={f.image?.file ? locUrl(f.image.location_id, f.image.file) : ''}
        onChange={url => setFrame(i, { image: { location_id: placeOf(url), file: url ? fileOf(url) : '' } })} />}
      {what === 'prompt' && <Field label={t('Image prompt')} hint={f.stored ? t('The picture is made; another prompt makes another one.') : t('Not made yet')}>
        <textarea className="ga-input" aria-label={t('Image prompt')} rows={3} maxLength={status.limits.prompt} value={f.prompt ?? ''}
          onChange={e => setFrame(i, { prompt: e.target.value })} /></Field>}
    </fieldset>
  }

  return <section className="ga-form" style={{ gap: 8 }}>
    <div className="ga-form-section-label">{title}</div>
    <div role="status">{busy ? t('Building…') : built ? t('Built') : t('Not built yet')}
      {kind === 'screen' && built && status.waiting > 0 && <>{' · '}{t('Pictures still to be made')}: {status.waiting}{' '}
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy || status.generating} onClick={() => { void pictures() }}>
          {t(status.generating ? 'Generating…' : 'Make the pictures')}</button></>}
    </div>
    {error && <p role="alert">{error}</p>}
    <fieldset disabled={busy || status.generating} className="ga-fieldset">
      {kind === 'screen' ? <>
        <div className="prop-overview-short-fields">
          {size(screen.size_m, v => patchScreen({ size_m: v }))}
          {choice('Mounting', screen.mount, status.mounts, v => patchScreen({ mount: v }))}
          {colour('Case colour', screen.back_color, v => patchScreen({ back_color: v }))}
        </div>
        <div className="prop-overview-short-fields">
          {choice('Playback', screen.mode, status.screen_modes, setMode)}
          {number('Seconds per picture', screen.interval_s, status.limits.interval_s, 0.5, v => patchScreen({ interval_s: v }))}
          {choice('Picture change', screen.transition, status.transitions, v => patchScreen({ transition: v }))}
          {choice('Glitches', screen.glitch, status.glitches, v => patchScreen({ glitch: v }))}
        </div>
        {screen.scroll && <div className="prop-overview-short-fields">
          {choice('Direction', screen.scroll.dir, status.dirs, v => patchScreen({ scroll: { ...screen.scroll!, dir: v } }))}
          {number('Speed (m/s)', screen.scroll.speed_mps, status.limits.speed_mps, 0.05, v => patchScreen({ scroll: { ...screen.scroll!, speed_mps: v } }))}
        </div>}
        {screen.ticker && <>
          <Field label={t('Ticker text')}><input className="ga-input" aria-label={t('Ticker text')} maxLength={status.limits.ticker_text} value={screen.ticker.text}
            onChange={e => patchScreen({ ticker: { ...screen.ticker!, text: e.target.value } })} /></Field>
          <div className="prop-overview-short-fields">
            {number('Speed (m/s)', screen.ticker.speed_mps, status.limits.speed_mps, 0.05, v => patchScreen({ ticker: { ...screen.ticker!, speed_mps: v } }))}
            {colour('Letter colour', screen.ticker.color, v => patchScreen({ ticker: { ...screen.ticker!, color: v } }))}
            {colour('Background', screen.ticker.back_color, v => patchScreen({ ticker: { ...screen.ticker!, back_color: v } }))}
          </div>
        </>}
        {screen.frames.map(frame)}
        <button type="button" className="ga-btn ga-btn-sm" disabled={screen.frames.length >= status.limits.frames}
          onClick={() => patchScreen({ frames: [...screen.frames, NEW_FRAME.board] })}>{t('Add picture')}</button>
      </> : kind === 'effect' ? <>
        <div className="prop-overview-short-fields">
          {choice('What it is', effect.effect, status.effects, v => { touched.current = true; setEffect(NEW_EFFECT[v] ?? { effect: v }) })}
          {effect.effect === 'steam' ? <>
            {choice('Amount', effect.amount ?? 'medium', status.amounts, v => patchEffect({ amount: v }))}
            {number('Width (m)', effect.size_m ?? 0.5, status.limits.steam_size_m, 0.1, v => patchEffect({ size_m: v }))}
            {number('Height (m)', effect.height_m ?? 2, status.limits.steam_height_m, 0.1, v => patchEffect({ height_m: v }))}
            {colour('Colour', effect.color ?? '#cfd6da', v => patchEffect({ color: v }))}
          </> : <>
            {number('Length (m)', effect.length_m ?? 6, status.limits.length_m, 0.1, v => patchEffect({ length_m: v }))}
            {number('Sag (m)', effect.sag_m ?? 0.4, status.limits.sag_m, 0.05, v => patchEffect({ sag_m: v }))}
            {number('Swing (°)', effect.amplitude_deg ?? 6, status.limits.amplitude_deg, 0.5, v => patchEffect({ amplitude_deg: v }))}
            {number('Seconds per swing', effect.period_s ?? 3, status.limits.sway_period_s, 0.1, v => patchEffect({ period_s: v }))}
          </>}
        </div>
        {effect.colors && <div className="ga-form-row">
          {effect.colors.map((c, i) => <span key={i}>{colour('Colour', c,
            v => patchEffect({ colors: effect.colors!.map((old, k) => (k === i ? v : old)) }), ` ${i + 1}`)}</span>)}
          <button type="button" className="ga-btn ga-btn-sm" disabled={effect.colors.length >= 6}
            onClick={() => patchEffect({ colors: [...effect.colors!, effect.colors![effect.colors!.length - 1]] })}>{t('Add colour')}</button>
          <button type="button" className="ga-btn ga-btn-sm" disabled={effect.colors.length < 2}
            onClick={() => patchEffect({ colors: effect.colors!.slice(0, -1) })}>{t('Remove colour')}</button>
        </div>}
        {effect.effect !== 'steam' && <p className="ga-hint">{t('It hangs from its upper edge, along the left–right axis. Lift the placement so that the edge meets the hooks.')}</p>}
      </> : <>
        <div className="prop-overview-short-fields">
          {choice('Shows', Object.keys(holo.source)[0], ['glyph', 'text', 'prop_id'],
            v => patchHolo({ source: { [v]: v === 'glyph' ? 'bowl' : v === 'text' ? 'OPEN' : '' } }))}
          {size(holo.size_m, v => patchHolo({ size_m: v }))}
          {colour('Colour', holo.color, v => patchHolo({ color: v }))}
        </div>
        {holo.source.glyph !== undefined && glyphs([holo.source.glyph], id => patchHolo({ source: { glyph: id } }))}
        {holo.source.text !== undefined && <Field label={t('Text')}><textarea className="ga-input" aria-label={t('Text')} rows={2} value={holo.source.text}
          onChange={e => patchHolo({ source: { text: e.target.value } })} /></Field>}
        {holo.source.prop_id !== undefined && <Field label={t('Library prop')}>
          <select className="ga-input" aria-label={t('Library prop')} value={holo.source.prop_id} onChange={e => patchHolo({ source: { prop_id: e.target.value } })}>
            {!props.some(p => p.id === holo.source.prop_id) && <option value={holo.source.prop_id}>{holo.source.prop_id || '—'}</option>}
            {props.map(p => <option key={p.id} value={p.id}>{p.name || p.id}</option>)}
          </select></Field>}
        <div className="prop-overview-short-fields">
          {choice('How it moves', holo.mode, status.hologram_modes, v => patchHolo({ mode: v }))}
          {holo.mode !== 'still' && number('Seconds per round', holo.period_s, status.limits.period_s, 0.5, v => patchHolo({ period_s: v }))}
          {flag('Collapses now and then', holo.flicker, v => patchHolo({ flicker: v }))}
          {flag('Scan lines', holo.scanlines, v => patchHolo({ scanlines: v }))}
        </div>
      </>}
      <button type="button" className="ga-btn ga-btn-primary" onClick={() => { void build() }}>{t('Build')}</button>
      <p className="ga-hint">{t('The build sets the size and the light of this variant; a light changed by hand stays.')}</p>
    </fieldset>
  </section>
}
