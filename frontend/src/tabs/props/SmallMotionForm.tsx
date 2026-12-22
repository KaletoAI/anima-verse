import { useEffect, useState, type ReactNode } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import type { SmallMotion } from './propTypes'

type Kind = 'spin' | 'sway' | 'steam' | 'blink'
const KINDS: Array<[Kind, string]> = [['spin', 'Turns'], ['sway', 'Sways in the wind'], ['steam', 'Steams'], ['blink', 'Blinks']]
/** The server's own defaults (`app/core/small_motion.py`); it checks every value. */
const FRESH: Record<Kind, SmallMotion> = {
  spin: { kind: 'spin', axis: 'y', rpm: 60, reverse: false },
  sway: { kind: 'sway', pivot: 'top', axis: 'x', amplitude_deg: 6, period_s: 3 },
  steam: { kind: 'steam', size_m: 0.5, height_m: 2, amount: 'medium', color: '#cfd6da' },
  blink: { kind: 'blink', pattern: 'blink', period_s: 2, on_share: 0.5, phase: 0 },
}
const NAMES: Record<string, string> = {
  x: 'Left–right axis', y: 'Upright axis', z: 'Front–back axis', top: 'Hangs (upper edge)', bottom: 'Stands (lower edge)',
  light: 'Little', medium: 'Medium', heavy: 'Much', blink: 'Even', double: 'Double flash', sequence: 'One part after the other',
}

/** How a prop moves (Paket 6): one motion with its values. `rest` are the choices without values, `''` first; the value of
 *  a chosen one goes to `onRest`. The parts come from the model of `propId`. */
export function SmallMotionForm({ propId, value, chosen, rest, onChange, onRest, reloadKey = 0 }: {
  propId: string
  value: SmallMotion | null
  /** The chosen rest option while `value` is null. */
  chosen: string
  rest: Array<{ id: string; label: string }>
  onChange: (motion: SmallMotion) => void
  onRest: (id: string) => void
  reloadKey?: number
}) {
  const { t } = useI18n()
  const [parts, setParts] = useState<Array<{ name: string; glows: boolean }>>([])
  const wantsParts = !!value && value.kind !== 'steam'
  useEffect(() => {
    if (!wantsParts) return
    let cancelled = false
    void apiGet<{ parts?: Array<{ name: string; glows: boolean }> }>(`/world/props/${encodeURIComponent(propId)}/variants/0/motion`)
      .then(data => { if (!cancelled) setParts(data.parts || []) }).catch(() => { if (!cancelled) setParts([]) })
    return () => { cancelled = true }
  }, [propId, wantsParts, reloadKey])

  const set = (values: Partial<SmallMotion>) => { if (value) onChange({ ...value, ...values }) }
  const number = (label: string, now: number | undefined, min: number, max: number, step: number, onPick: (v: number) => void): ReactNode =>
    <Field label={t(label)}>
      <input className="ga-input" type="number" aria-label={t(label)} min={min} max={max} step={step} value={now ?? ''}
        onChange={e => { const v = e.target.valueAsNumber; if (Number.isFinite(v)) onPick(Math.max(min, Math.min(max, v))) }} />
    </Field>
  const choice = (label: string, now: string | undefined, options: string[], onPick: (v: string) => void): ReactNode =>
    <Field label={t(label)}>
      <select className="ga-input" aria-label={t(label)} value={now} onChange={e => onPick(e.target.value)}>
        {options.map(id => <option key={id} value={id}>{t(NAMES[id])}</option>)}
      </select>
    </Field>
  const picked = value?.parts ?? []
  const usable = parts.filter(p => value?.kind !== 'blink' || p.glows)
  const missing = picked.filter(name => !parts.some(p => p.name === name))
  const pick = (name: string) => {
    const next = picked.includes(name) ? picked.filter(p => p !== name) : [...picked, name]
    const seconds = value?.seconds && next.map(p => value.seconds![picked.indexOf(p)] ?? 5)
    set({ parts: next.length ? next : undefined, ...(seconds ? { seconds } : {}) })
  }
  const setPattern = (pattern: string) => onChange(pattern === 'sequence'
    ? { kind: 'blink', pattern, parts: usable.map(p => p.name).slice(0, 8), seconds: usable.slice(0, 8).map(() => 5) }
    : { ...FRESH.blink, pattern, parts: value?.parts })

  return <>
    <div className="prop-overview-short-fields">
      <Field label={t('How it moves')}>
        <select className="ga-input" aria-label={t('How it moves')} value={value ? value.kind : chosen}
          onChange={e => {
            const kind = e.target.value as Kind
            if (kind in FRESH) onChange(FRESH[kind])
            else onRest(e.target.value)
          }}>
          {rest.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
          {KINDS.map(([id, label]) => <option key={id} value={id}>{t(label)}</option>)}
        </select>
      </Field>
      {value?.kind === 'spin' && <>
        {choice('Turns about', value.axis, ['x', 'y', 'z'], axis => set({ axis }))}
        {number('Turns per minute', value.rpm, 1, 300, 1, rpm => set({ rpm }))}
      </>}
      {value?.kind === 'sway' && <>
        {choice('Fixed at', value.pivot, ['top', 'bottom'], pivot => set({ pivot }))}
        {choice('Turns about', value.axis, ['x', 'z'], axis => set({ axis }))}
        {number('Swing (°)', value.amplitude_deg, 0.5, 30, 0.5, amplitude_deg => set({ amplitude_deg }))}
        {number('Seconds per swing', value.period_s, 0.5, 20, 0.1, period_s => set({ period_s }))}
      </>}
      {value?.kind === 'steam' && <>
        {choice('Amount', value.amount, ['light', 'medium', 'heavy'], amount => set({ amount }))}
        {number('Width (m)', value.size_m, 0.1, 5, 0.1, size_m => set({ size_m }))}
        {number('Height (m)', value.height_m, 0.3, 15, 0.1, height_m => set({ height_m }))}
        <Field label={t('Colour')}><input type="color" aria-label={t('Colour')} value={value.color} onChange={e => set({ color: e.target.value })} /></Field>
        {value.at && ['Point x (m)', 'Point y (m)', 'Point z (m)'].map((label, i) => <span key={label}>{number(label, value.at![i], -50, 50, 0.05,
          v => set({ at: value.at!.map((old, j) => (j === i ? v : old)) as [number, number, number] }))}</span>)}
      </>}
      {value?.kind === 'blink' && <>
        {choice('Rhythm', value.pattern, usable.length > 1 || value.pattern === 'sequence' ? ['blink', 'double', 'sequence'] : ['blink', 'double'], setPattern)}
        {value.pattern !== 'sequence' && <>
          {number('Seconds per blink', value.period_s, 0.4, 20, 0.1, period_s => set({ period_s }))}
          {number('Share lit', value.on_share, 0.05, 0.95, 0.05, on_share => set({ on_share }))}
          {number('Offset (0…1)', value.phase, 0, 1, 0.05, phase => set({ phase }))}
        </>}
        {value.pattern === 'sequence' && picked.map((name, i) => <Field key={name} label={`${name} (s)`}>
          <input className="ga-input" type="number" aria-label={`${name} (s)`} min={0.2} max={120} step={0.5} value={value.seconds?.[i] ?? 5}
            onChange={e => { const v = e.target.valueAsNumber
              if (Number.isFinite(v)) set({ seconds: picked.map((_, k) => (k === i ? Math.max(0.2, Math.min(120, v)) : value.seconds?.[k] ?? 5)) }) }} />
        </Field>)}
      </>}
    </div>
    {value?.kind === 'spin' && <label className="ga-form-row"><input type="checkbox" checked={!!value.reverse}
      onChange={e => set({ reverse: e.target.checked })} />{t('The other way round')}</label>}
    {value?.kind === 'steam' && <label className="ga-form-row"
      title={t('Metres of the prop before it is turned: x right, y up, z front, from the middle of its footprint on the ground.')}>
      <input type="checkbox" checked={!!value.at} onChange={e => set({ at: e.target.checked ? [0, 1, 0] : undefined })} />{t('From a point of its own (else from the top)')}</label>}
    {wantsParts && usable.length + missing.length > 0 && <div className="ga-form-row" style={{ flexWrap: 'wrap', gap: 4 }}
      title={t('Only these parts of the model move; none picked = the whole prop.')}>
      <span className="ga-hint">{t('Parts that move')}</span>
      {[...usable.map(p => p.name), ...missing].map(name => <button key={name} type="button" aria-pressed={picked.includes(name)}
        className={`ga-btn ga-btn-xs${picked.includes(name) ? ' ga-btn-primary' : ''}`} onClick={() => pick(name)}>
        {missing.includes(name) ? `${name} (${t('missing')})` : name}</button>)}
    </div>}
  </>
}
