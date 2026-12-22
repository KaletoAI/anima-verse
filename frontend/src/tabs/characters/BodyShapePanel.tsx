/**
 * The Base body tab's way "Body from: Sliders" (`docs/superpowers/specs/2026-12-22-body-sliders-design.md`).
 *
 * - `BodySourceSwitch`: Picture | Sliders, saved on its own (`PUT …/base-body/shape`); nothing runs — the base model
 *   of the chosen way reads as due when it is not stored yet, and switching back finds the other one again.
 * - `BodyShapePanel`: the sliders by body region, a preset for the build, Reset (the start values of the profile's
 *   gender and age), Discard and Save. The values are a draft the tab holds (`BodyShapePreview` shows it live). Inside a
 *   region they run from top to bottom under headings, the eye and eyebrow colours under theirs; the last tab holds the
 *   skin tone.
 * - `TemplateRow`: shipped starting points and own templates, shared by all characters.
 */
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { SubTabs } from './StepRows'
import { positionOf, sameValues, shownValue, skinColour, valueAt, valueOf, withValue } from './bodyShapeModel'
import type { BodyShapeInfo, OwnPreset, PictureRun, ShapeValues, SkinColour, SkinValues } from './bodyShapeModel'

/** What a slider body cannot do yet. */
const LIMITS = 'A hairstyle of the type “In the body” is not shown on a body from sliders — pick HairDeck, HAAR or SAFE-Hair for it.'
/** The sub-tab beside the body regions. */
const SKIN_GROUP = 'skin'

export function BodySourceSwitch({ shape, disabled, onSource }: {
  shape: BodyShapeInfo
  disabled: boolean
  onSource: (source: BodyShapeInfo['source']) => void
}) {
  const { t } = useI18n()
  const sliders = shape.source === 'sliders'
  const choice = (source: BodyShapeInfo['source'], label: string, title: string, off = false) => (
    <button type="button" className={`ga-btn ga-btn-sm${shape.source === source ? ' ga-btn-primary' : ''}`}
      aria-pressed={shape.source === source} disabled={disabled || off} title={title}
      onClick={() => { if (shape.source !== source) onSource(source) }}>{label}</button>
  )
  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
      <span>{t('Body from')}:</span>
      {choice('picture', t('Picture'), t('Reference picture → four views → mesh → rig (hub jobs)'))}
      {choice('sliders', t('Sliders'), shape.refused ? t(shape.refused)
        : t('A body shaped with sliders: built on this server in under a minute, no hub job'), !!shape.refused)}
      {shape.refused ? <span className="ga-hint">{t(shape.refused)}</span>
        : sliders ? <span className="ga-hint">{t(LIMITS)}</span> : null}
    </div>
  )
}

export function BodyShapePanel({ character, shape, draft, group, disabled, onGroup, onDraft, onSave }: {
  character: string
  shape: BodyShapeInfo
  draft: ShapeValues
  /** The open region (`SKIN_GROUP` = the skin); the preview's camera follows it. */
  group: string
  disabled: boolean
  onGroup: (group: string) => void
  /** null = back to the saved values. */
  onDraft: (values: ShapeValues | null) => void
  onSave: () => void
}) {
  const { t } = useI18n()
  const rows = shape.sliders.filter((s) => s.group === group)
  const sections = [...new Set(rows.map((s) => s.section))]
  const changed = !sameValues(draft, shape, shape.sliders)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || sameValues(draft, shape.start, shape.sliders)}
          title={t('All sliders back to the start: gender and age from the profile, everything else average')}
          onClick={() => onDraft(shape.start)}>{t('Reset')}</button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || !changed}
          onClick={() => onDraft(null)}>{t('Discard')}</button>
        <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={disabled || !changed}
          title={t('Only this character: the next build makes its body from these values')}
          onClick={onSave}>{t('Save for this character')}</button>
        <span className="ga-hint">{changed ? t('Not saved yet') : t('Saved — Run all builds the body when it is due')}</span>
      </div>
      <TemplateRow character={character} shape={shape} draft={draft} disabled={disabled} onDraft={onDraft}>
        <FromPicture character={character} disabled={disabled} onDraft={onDraft} />
      </TemplateRow>
      <SubTabs tabs={[...shape.groups.map((g) => ({ id: g.id, label: t(g.label) })), { id: SKIN_GROUP, label: t('Skin') }]} value={group} onChange={onGroup} />
      {group === SKIN_GROUP ? <SkinControls shape={shape} skin={draft.skin} disabled={disabled}
        onSkin={(skin) => onDraft({ ...draft, skin })} /> : null}
      {sections.map((section) => (
      <div key={section} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {section ? <div style={{ fontWeight: 600, fontSize: 12, borderBottom: '1px solid var(--border, #30363d)' }}>{t(section)}</div> : null}
      {section === 'Eyes' ? <Swatches label={t('Eye colour')} colours={shape.skin_catalog.eyes} value={draft.skin.eyes}
        disabled={disabled} onPick={(eyes) => onDraft({ ...draft, skin: { ...draft.skin, eyes } })} /> : null}
      {section === 'Forehead and eyebrows' ? <Swatches label={t('Eyebrow colour')} colours={shape.skin_catalog.brows}
        value={draft.skin.brows} disabled={disabled}
        onPick={(brows) => onDraft({ ...draft, skin: { ...draft.skin, brows } })} /> : null}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '8px 14px' }}>
        {rows.filter((s) => s.section === section).map((s) => {
          const value = valueOf(draft, s), first = valueOf(shape.start, s)
          return (
            <div key={s.key} className="ga-model3d-slider" style={{ gap: 0, fontSize: 12, minWidth: 0 }}>
              <SliderHead label={t(s.label)} shown={shownValue(s, value)} disabled={disabled || value === first}
                onReset={() => onDraft(withValue(draft, s, first))} />
              <input type="range" min={s.scale.length ? 0 : s.min} max={s.scale.length ? 1 : s.max}
                step={s.key === 'age' ? 0.001 : 0.01} value={positionOf(s, value)}
                disabled={disabled} aria-label={t(s.label)}
                onChange={(e) => onDraft(withValue(draft, s, valueAt(s, Number(e.target.value))))} />
              <span className="ga-hint" style={{ display: 'flex', justifyContent: 'space-between', gap: 4, fontSize: 10 }}>
                <span>{t(s.low)}</span><span>{t(s.high)}</span>
              </span>
            </div>
          )
        })}
      </div>
      </div>
      ))}
      <div className="ga-hint">
        {shape.height_known ? t('Height from the profile') : t('No height in the profile — the default is used')}: {shape.height_cm} cm
      </div>
    </div>
  )
}

/** One colour out of the server's named ones (eyes, eyebrows): under the heading of the part it colours. */
function Swatches({ label, colours, value, disabled, onPick }: {
  label: string
  colours: SkinColour[]
  value: string
  disabled: boolean
  onPick: (id: string) => void
}) {
  const { t } = useI18n()
  return (
    <div role="group" aria-label={label} style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', fontSize: 12 }}>
      <span style={{ minWidth: 70 }}>{label}</span>
      {colours.map((c) => (
        <button key={c.id} type="button" className={`ga-btn ga-btn-sm${value === c.id ? ' ga-btn-primary' : ''}`}
          aria-pressed={value === c.id} disabled={disabled} onClick={() => onPick(c.id)}>
          <span aria-hidden style={{ display: 'inline-block', width: 12, height: 12, borderRadius: 6, marginRight: 5,
            verticalAlign: '-1px', background: c.colour, border: '1px solid rgba(255,255,255,.35)' }} />
          {t(c.label)}
        </button>
      ))}
    </div>
  )
}

const values = ({ phenotypes, details, skin }: ShapeValues): ShapeValues => ({ phenotypes, details, skin })

/** The templates: pick one (it fills the draft), save the shown values as an own one, delete an own one. They are
 *  shared by all characters; the character itself changes only with "Save for this character". */
function TemplateRow({ character, shape, draft, disabled, onDraft, children }: {
  character: string
  shape: BodyShapeInfo
  draft: ShapeValues
  disabled: boolean
  onDraft: (values: ShapeValues) => void
  children?: ReactNode
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [own, setOwn] = useState(shape.own_presets)
  const [picked, setPicked] = useState('')
  /** The name being typed; null = the field is closed. */
  const [name, setName] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)
  const path = `/characters/${encodeURIComponent(character)}/base-body/shape/presets`
  const ownPicked = own.find((p) => p.id === picked)
  const replaces = name !== null && own.some((p) => p.name.toLowerCase() === name.trim().toLowerCase())
  const run = async (work: () => Promise<{ own_presets: OwnPreset[]; saved?: string }>, done: string) => {
    setBusy(true)
    try {
      const answer = await work()
      setOwn(answer.own_presets)
      setPicked(answer.saved ?? '')
      setName(null)
      setDeleting(false)
      toast(done, 'success')
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally { setBusy(false) }
  }
  const save = () => { if (name?.trim()) void run(() => apiPost(path, { name, ...values(draft) }), t('Template saved')) }
  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <select className="ga-input" style={{ width: 'auto' }} value={picked} disabled={disabled || busy} aria-label={t('Preset')}
        onChange={(e) => {
          setPicked(e.target.value)
          setDeleting(false)
          const mine = own.find((p) => p.id === e.target.value)
          const shipped = shape.presets.find((p) => p.id === e.target.value)
          if (mine) onDraft(values(mine))
          else if (shipped) onDraft({ ...draft, phenotypes: { ...draft.phenotypes, ...shipped.phenotypes } })
        }}>
        <option value="" disabled>{t('Preset')}…</option>
        {own.length ? (
          <optgroup label={t('My templates')}>{own.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</optgroup>
        ) : null}
        <optgroup label={t('Build of the body')}>
          {shape.presets.map((p) => <option key={p.id} value={p.id}>{t(p.label)}</option>)}
        </optgroup>
      </select>
      {name === null ? (
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
          title={t('Keeps all sliders and the skin under a name, for every character. This character is not changed.')}
          onClick={() => setName(ownPicked?.name ?? '')}>{t('Save as template')}…</button>
      ) : (
        <form style={{ display: 'flex', gap: 6 }} onSubmit={(e) => { e.preventDefault(); save() }}>
          <input className="ga-input" style={{ width: 180 }} value={name} maxLength={60} autoFocus disabled={busy}
            placeholder={t('Name of the template')} aria-label={t('Name of the template')}
            onChange={(e) => setName(e.target.value)} />
          <button type="submit" className="ga-btn ga-btn-sm" disabled={busy || !name.trim()}>
            {replaces ? t('Replace template') : t('Create template')}</button>
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => setName(null)}>{t('Cancel')}</button>
        </form>
      )}
      {ownPicked && name === null ? (
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => setDeleting(true)}>
          {t('Delete template')}</button>
      ) : null}
      {children}
      <ConfirmDialog open={deleting && !!ownPicked} title={t('Delete template')} message={t('“{name}” is removed for every character. Characters built from it keep their body.').replace('{name}', ownPicked?.name ?? '')}
        confirmLabel={t('Delete')} danger onClose={() => setDeleting(false)}
        onConfirm={() => { if (ownPicked) void run(() => apiDelete(`${path}/${encodeURIComponent(ownPicked.id)}`), t('Template deleted')) }} />
    </div>
  )
}

/** The picture body as slider values (`body_from_picture.py`, about a minute on the server): they land in the draft. A run
 *  that goes when the tab opens is picked up again. */
function FromPicture({ character, disabled, onDraft }: {
  character: string
  disabled: boolean
  onDraft: (values: ShapeValues) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [running, setRunning] = useState(false)
  const path = `/characters/${encodeURIComponent(character)}/base-body/shape/from-picture`
  const latest = useRef({ onDraft, toast, t })
  useEffect(() => { latest.current = { onDraft, toast, t } })
  useEffect(() => {
    let alive = true
    // a run that ended while this tab was closed still hands over its result, once
    void apiGet<PictureRun>(path).then((run) => {
      if (alive && (run.running || (run.id && run.id === sessionStorage.getItem(path)))) setRunning(true)
    }, () => undefined)
    return () => { alive = false }
  }, [path])
  useEffect(() => {
    if (!running) return
    let alive = true
    let timer = 0
    const poll = async () => {
      let run: PictureRun | null = null
      try { run = await apiGet<PictureRun>(path) } catch { /* the next poll asks again */ }
      if (!alive) return
      if (!run || run.running) { timer = window.setTimeout(() => { void poll() }, 2000); return }
      const { onDraft: put, toast: say, t: tr } = latest.current
      setRunning(false)
      sessionStorage.removeItem(path)
      if (run.result) {
        put(values(run.result))
        say(tr('Sliders set to come near the picture body: half of the skin within {mm} mm, single places more than {far} mm off. Save to keep them.')
          .replace('{mm}', String(run.result.accuracy.surface_p50_mm))
          .replace('{far}', String(run.result.accuracy.surface_p95_mm)), 'success')
      } else say(tr('Error') + ': ' + (run.error || tr('The run was interrupted')), 'error')
    }
    timer = window.setTimeout(() => { void poll() }, 1500)
    return () => { alive = false; window.clearTimeout(timer) }
  }, [running, path])
  const start = async () => {
    try {
      const run = await apiPost<PictureRun>(path, {})
      sessionStorage.setItem(path, run.id)
      setRunning(true)
    }
    catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') }
  }
  return (
    <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || running} onClick={() => { void start() }}
      title={t('Sets the sliders and the skin tone to come near the body from the picture. Takes about a minute on this server, no hub job; nothing is saved.')}>
      {running ? t('Converting…') : t('Take from the picture')}</button>
  )
}

/** A slider's name, its value and the button back to the start value. */
function SliderHead({ label, shown, disabled, onReset }: {
  label: string
  shown: ReactNode
  disabled: boolean
  onReset: () => void
}) {
  const { t } = useI18n()
  const back = t('Back to the start value')
  return (
    <span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 4 }}>
      <span>{label}</span>
      <span style={{ display: 'flex', alignItems: 'center', gap: 4, fontVariantNumeric: 'tabular-nums' }}>
        {shown}
        <button type="button" className="ga-btn ga-btn-sm" style={{ padding: '0 5px', lineHeight: '16px' }}
          disabled={disabled} title={back} aria-label={`${label}: ${back}`} onClick={onReset}>↺</button>
      </span>
    </span>
  )
}

/** The skin of the body: two sliders over the colours the server lists. */
function SkinControls({ shape, skin, disabled, onSkin }: {
  shape: BodyShapeInfo
  skin: SkinValues
  disabled: boolean
  onSkin: (skin: SkinValues) => void
}) {
  const { t } = useI18n()
  const { tones, start } = shape.skin_catalog
  const slider = (key: 'tone' | 'warmth', label: string, low: string, high: string, colours: string[]) => (
    <div className="ga-model3d-slider" style={{ gap: 0, fontSize: 12, minWidth: 0 }}>
      <SliderHead label={label} shown={String(Math.round(skin[key] * 100))} disabled={disabled || skin[key] === start[key]}
        onReset={() => onSkin({ ...skin, [key]: start[key] })} />
      <span aria-hidden style={{ height: 6, borderRadius: 3, background: `linear-gradient(to right, ${colours.join(', ')})` }} />
      <input type="range" min={0} max={1} step={0.01} value={skin[key]} disabled={disabled} aria-label={label}
        onChange={(e) => onSkin({ ...skin, [key]: Number(e.target.value) })} />
      <span className="ga-hint" style={{ display: 'flex', justifyContent: 'space-between', gap: 4, fontSize: 10 }}>
        <span>{low}</span><span>{high}</span>
      </span>
    </div>
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '8px 14px' }}>
        {slider('tone', t('Skin tone'), t('Light skin'), t('Dark skin'),
          tones[0].map((_, i, row) => skinColour(tones, { ...skin, tone: i / (row.length - 1) })))}
        {slider('warmth', t('Warmth of the skin'), t('Rosy'), t('Golden'),
          tones.map((_, i) => skinColour(tones, { ...skin, warmth: i / (tones.length - 1) })))}
      </div>
      <div className="ga-hint">{t('The live preview shows the skin tone and the eyes; eyebrows and lips come with the built body.')}</div>
    </div>
  )
}
