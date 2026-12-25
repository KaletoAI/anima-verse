import { useEffect, useRef, useState } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPut } from '../../lib/api'
import { useDraft, useUnsavedGuard } from '../../lib/useDraft'
import type { SignSpec } from './propTypes'

interface SignStatus {
  spec: SignSpec
  built: boolean
  forms: string[]
  glyphs: string[]
  frames: string[]
  backplates: string[]
  mounts: string[]
  styles: string[]
  flickers: string[]
  limits: { text: number; glyphs: number; size_m: [number, number] }
}

const NAMES: Record<string, string> = {
  band: 'Horizontal band', blade: 'Blade (stands out from the wall)', box: 'Light box', vertical: 'Vertical', roof: 'Roof sign',
  none: 'None', sheet: 'Sheet metal', grid: 'Grid', wall: 'Wall', floor: 'Floor',
  tube: 'Neon tube', block: 'Block letters', neon: 'Neon', pulse: 'Pulse', buzz: 'Failing tube',
}

/** The characters a broken position counts: the text without line breaks, then the glyphs. */
const characters = (spec: SignSpec) => [...Array.from(spec.text.replace(/\n/g, '')), ...spec.glyphs]

const brokenMode = (spec: SignSpec, index: number): 'lit' | 'dark' | 'flicker' => {
  const hit = spec.broken.find(b => (typeof b === 'number' ? b : b.index) === index)
  return hit === undefined ? 'lit' : typeof hit === 'number' ? 'dark' : hit.mode
}

/** The neon sign of one prop variant: text, form, colours, broken letters. Building takes no image backend. */
export function SignBuildPanel({ base, prepareBase, onBuilt }: {
  base: string
  prepareBase: (label: string) => Promise<string | null>
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const [status, setStatus] = useState<SignStatus | null>(null)
  const { draft: spec, setDraft: setSpec, load: loadSpec, dirty } = useDraft<SignSpec>()
  useUnsavedGuard(dirty)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    let cancelled = false
    void apiGet<SignStatus>(`${base}/sign`).then(data => {
      if (!cancelled) { setStatus(data); loadSpec(data.spec) }
    }).catch((e: Error) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true; alive.current = false }
  }, [base, loadSpec])

  if (!spec || !status) return <section>
    <div className="ga-form-section-label">{t('Neon sign')}</div>
    {error && <p role="alert">{error}</p>}
  </section>

  const patch = (values: Partial<SignSpec>) => setSpec({ ...spec, ...values })
  // Other characters mean other positions: a changed text or glyph list keeps no broken entry.
  const patchContent = (values: Partial<Pick<SignSpec, 'text' | 'glyphs'>>) => setSpec({ ...spec, ...values, broken: [] })
  const cycle = (index: number) => {
    const mode = brokenMode(spec, index)
    const rest = spec.broken.filter(b => (typeof b === 'number' ? b : b.index) !== index)
    patch({ broken: mode === 'lit' ? [...rest, index] : mode === 'dark' ? [...rest, { index, mode: 'flicker' }] : rest })
  }
  const setForm = (form: string) => patch({
    form,
    backplate: form === 'box' ? 'box' : form === 'roof' ? 'none' : spec.backplate,
    mount: form === 'roof' && spec.mount === 'wall' ? 'roof' : spec.mount,
    broken: form === 'box' ? [] : spec.broken,
  })
  const build = async () => {
    if (busy) return
    setBusy(true); setError('')
    try {
      const target = await prepareBase(t('Build the sign'))
      if (!target || !alive.current) return
      const saved = await apiPut<SignSpec>(`${target}/sign`, spec)
      if (alive.current) { loadSpec(saved); setStatus({ ...status, built: true }) }
      await onBuilt()
    } catch (e) { if (alive.current) setError((e as Error).message) }
    finally { if (alive.current) setBusy(false) }
  }
  const select = (label: string, key: 'backplate' | 'mount' | 'style' | 'flicker', options: string[]) => <Field label={t(label)}>
    <select className="ga-input" aria-label={t(label)} value={spec[key]} onChange={e => patch({ [key]: e.target.value })}>
      {options.map(id => <option key={id} value={id}>{t(NAMES[id] ?? id)}</option>)}
    </select>
  </Field>
  const size = (label: string, axis: 0 | 1) => <Field label={t(label)}>
    <input className="ga-input" type="number" aria-label={t(label)} min={status.limits.size_m[0]} max={status.limits.size_m[1]} step={0.1}
      value={spec.size_m[axis]} onChange={e => {
        if (!Number.isFinite(e.target.valueAsNumber)) return
        const next: [number, number] = [...spec.size_m]
        next[axis] = e.target.valueAsNumber
        patch({ size_m: next })
      }} />
  </Field>

  return <section className="ga-form" style={{ gap: 8 }}>
    <div className="ga-form-section-label">{t('Neon sign')}</div>
    <div role="status">{busy ? t('Building…') : status.built ? t('Built') : t('No sign built')}</div>
    {error && <p role="alert">{error}</p>}
    <fieldset disabled={busy} className="ga-fieldset">
      <Field label={t('Text')}>
        <textarea className="ga-input" aria-label={t('Text')} rows={2} maxLength={status.limits.text + 6} value={spec.text}
          onChange={e => patchContent({ text: e.target.value })} />
      </Field>
      <div className="ga-form-row">
        <Field label={t('Form')}>
          <select className="ga-input" aria-label={t('Form')} value={spec.form} onChange={e => setForm(e.target.value)}>
            {status.forms.map(id => <option key={id} value={id}>{t(NAMES[id] ?? id)}</option>)}
          </select>
        </Field>
        {size('Width (m)', 0)}
        {size('Height (m)', 1)}
      </div>
      <div className="ga-form-row">
        {select('Lettering', 'style', status.styles)}
        {select('Mounting', 'mount', spec.form === 'roof' ? status.mounts.filter(m => m !== 'wall') : status.mounts)}
        {select('Back plate', 'backplate', spec.form === 'box' ? ['box'] : status.backplates)}
        {select('Flicker', 'flicker', status.flickers)}
      </div>
      <div className="ga-form-row">
        {spec.colors.map((color, i) => <Field key={i} label={`${t('Tube colour')} ${i + 1}`}>
          <input type="color" aria-label={`${t('Tube colour')} ${i + 1}`} value={color}
            onChange={e => patch({ colors: spec.colors.map((c, k) => k === i ? e.target.value : c) })} />
          {i > 0 && <button type="button" className="ga-btn ga-btn-sm" onClick={() => patch({ colors: spec.colors.filter((_, k) => k !== i) })}>{t('Remove')}</button>}
        </Field>)}
        {spec.colors.length < 3 && <button type="button" className="ga-btn ga-btn-sm"
          onClick={() => patch({ colors: [...spec.colors, '#33d6ff'] })}>{t('Add colour')}</button>}
        <Field label={t('Plate colour')}>
          <input type="color" aria-label={t('Plate colour')} value={spec.back_color} onChange={e => patch({ back_color: e.target.value })} />
        </Field>
      </div>
      <Field label={t('Symbols and frame')}>
        <div className="ga-form-row" style={{ flexWrap: 'wrap', gap: 4 }}>
          {status.glyphs.map(id => {
            const on = spec.glyphs.includes(id)
            const frame = status.frames.includes(id)
            return <button key={id} type="button" aria-pressed={on} className={`ga-btn ga-btn-sm${on ? ' ga-btn-primary' : ''}`}
              disabled={!on && spec.glyphs.length >= status.limits.glyphs}
              onClick={() => patchContent({ glyphs: on ? spec.glyphs.filter(g => g !== id)
                : [...(frame ? spec.glyphs.filter(g => !status.frames.includes(g)) : spec.glyphs), id] })}>
              {id.replace(/_/g, ' ')}
            </button>
          })}
        </div>
      </Field>
      {spec.form !== 'box' && characters(spec).length > 0 && <Field label={t('Broken letters')}
        hint={t('Click a letter: lit, dark, failing.')}>
        <div className="ga-form-row" style={{ flexWrap: 'wrap', gap: 4 }}>
          {characters(spec).map((c, i) => {
            const mode = brokenMode(spec, i)
            const state = t(mode === 'lit' ? 'Lit' : mode === 'dark' ? 'Dark' : 'Failing tube')
            return c === ' ' ? <span key={i} style={{ width: 12 }} /> : <button key={i} type="button" title={state}
              aria-label={`${c}: ${state}`} className={`ga-btn ga-btn-sm${mode === 'lit' ? ' ga-btn-primary' : ''}`}
              style={mode === 'dark' ? { opacity: 0.45 } : mode === 'flicker' ? { borderStyle: 'dashed' } : undefined}
              onClick={() => cycle(i)}>{c.replace(/_/g, ' ')}</button>
          })}
        </div>
      </Field>}
      <button type="button" className="ga-btn ga-btn-primary" onClick={() => { void build() }}>{t('Build')}</button>
      <p className="ga-hint">{t('The build sets the size and the light of this variant; a light changed by hand stays.')}</p>
    </fieldset>
  </section>
}
