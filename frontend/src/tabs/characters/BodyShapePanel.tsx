/**
 * The Base body tab's way "Body from: Sliders" (`docs/superpowers/specs/2026-12-22-body-sliders-design.md`).
 *
 * - `BodySourceSwitch`: Picture | Sliders, a draft with its own Save (`PUT …/base-body/shape`); nothing runs — the base model
 *   of the chosen way reads as due when it is not stored yet, and switching back finds the other one again.
 * - `BodyShapePanel`: the sliders by body region, a preset for the build, Reset (the start values of the profile's
 *   gender and age), Discard and Save. The values are a draft the tab holds (`BodyShapePreview` shows it live). Inside a
 *   region they run from top to bottom under headings, the eye and eyebrow colours under theirs.
 *   The last two tabs hold the skin tone with the ready-made body skins, and the face texture.
 * - `HeadRow`: Head from: Sliders | Picture — the picture body's own head, shape and texture, on the slider body.
 * - `FaceTexture`: Painted | From the picture | a ready-made face. `SkinGallery` shows the ready-made ones as little pictures by
 *   origin, and by age inside an origin.
 * - `TemplateRow`: shipped starting points and own templates, shared by all characters.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { useRecordDraft } from '../../lib/useDraft'
import { SubTabs } from './StepRows'
import { HEAD_GROUPS, pictureShape, pictureTexture, positionOf, sameValues, shownValue, skinColour, valueAt, valueOf, withPicture, withValue } from './bodyShapeModel'
import type { BodyShapeInfo, OwnPreset, PictureHead, PictureRun, ReadySkin, ShapeValues, SkinColour, SkinValues } from './bodyShapeModel'

/** What a slider body cannot do yet. */
const LIMITS = 'A hairstyle of the type “In the body” is not shown on a body from sliders — pick HairDeck, HAAR or SAFE-Hair for it.'
/** The sub-tab beside the body regions. */
const SKIN_GROUP = 'skin'
const FACE_GROUP = 'face'
/** The part of a conversion that takes the picture body's head itself. */
const OWN_HEAD = 'own_head'
/** … and the one that takes its texture alone. */
const OWN_TEXTURE = 'own_texture'

export function BodySourceSwitch({ character, shape, disabled, onSave, onSaved, onDirty }: {
  character: string
  shape: BodyShapeInfo
  disabled: boolean
  /** Throws when it was refused. */
  onSave: (source: BodyShapeInfo['source']) => Promise<unknown>
  onSaved: () => void
  /** Run all rests meanwhile. */
  onDirty: (dirty: boolean) => void
}) {
  const { t } = useI18n()
  const stored = useMemo(() => ({ source: shape.source }), [shape.source])
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id: character, stored, save: async (_, next) => { await onSave(next.source); return {} } })
  useEffect(() => { onDirty(dirty) }, [dirty, onDirty])
  const sliders = draft.source === 'sliders'
  const choice = (source: BodyShapeInfo['source'], label: string, title: string, off = false) => (
    <button type="button" className={`ga-btn ga-btn-sm${draft.source === source ? ' ga-btn-primary' : ''}`}
      aria-pressed={draft.source === source} disabled={disabled || saving || off} title={title}
      onClick={() => set({ source })}>{label}</button>
  )
  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
      <span>{t('Body from')}:</span>
      {choice('picture', t('Picture'), t('Reference picture → four views → mesh → rig (hub jobs)'))}
      {choice('sliders', t('Sliders'), shape.refused ? t(shape.refused)
        : t('A body shaped with sliders: built on this server in under a minute, no hub job'), !!shape.refused)}
      <DetailToolbar inline dirty={dirty} saving={saving} disabled={disabled} onDiscard={discard}
        onSave={() => { void save().then((ok) => { if (ok) onSaved() }) }} />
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
  /** Reset is about the sliders: the head, the face texture and the body skin stay. */
  const start = { ...shape.start, skin: { ...shape.start.skin, face: draft.skin.face, body: draft.skin.body }, head: draft.head }
  const changed = !sameValues(draft, shape, shape.sliders)
  const picture = usePictureRun(character, (found) => onDraft(withPicture(draft, found)))
  /** The picture's head stays known while it is off, so switching back finds the same one again. */
  const [last, setLast] = useState<PictureHead | null>(null)
  const known = draft.head ?? last ?? shape.head ?? null
  const onHead = (head: PictureHead | null, face?: string) => { setLast(known); onDraft({ ...draft, head, skin: { ...draft.skin, face } }) }
  const female = (draft.phenotypes.gender ?? 1) >= 0.5
  const groupLabel = group === SKIN_GROUP ? t('Skin') : t(shape.groups.find((g) => g.id === group)?.label ?? '')
  const shaped = pictureShape(draft)
  const textured = pictureTexture(draft)
  const fromHead = shaped && (group === SKIN_GROUP ? textured : HEAD_GROUPS.includes(group))
  const off = disabled || fromHead
  /** The skin tone and the eyebrows come with the picture's texture. */
  const paintOff = disabled || textured
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <DetailToolbar inline dirty={changed} disabled={disabled} onSave={onSave} onDiscard={() => onDraft(null)}
        extra={<button type="button" className="ga-btn ga-btn-sm" disabled={disabled || sameValues(draft, start, shape.sliders)}
          title={t('All sliders back to the start: gender and age from the profile, everything else average')}
          onClick={() => onDraft(start)}>{t('Reset to default')}</button>} />
      <TemplateRow character={character} shape={shape} draft={draft} disabled={disabled} onDraft={onDraft} />
      <HeadRow known={known} head={draft.head ?? null} disabled={disabled || !!picture.running} running={picture.running}
        face={draft.skin.face ?? ''} onHead={onHead} onTake={(part) => picture.start(part, draft)} />
      <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
        <SubTabs tabs={[...shape.groups.map((g) => ({ id: g.id, label: t(g.label) })), { id: SKIN_GROUP, label: t('Skin') },
          { id: FACE_GROUP, label: t('Face texture') }]} value={group} onChange={onGroup} />
        {group === FACE_GROUP ? null : <button type="button" className="ga-btn ga-btn-sm" style={{ marginLeft: 'auto', flexShrink: 0 }}
          disabled={off || !!picture.running} aria-busy={picture.running === group}
          aria-label={t('“{group}” from the picture').replace('{group}', groupLabel)}
          title={(group === 'head' ? t('“Head” from the picture: sets the sliders of the whole face — head, eyes and brows, nose and cheeks, mouth and chin — to come near the body from the picture, all others stay. The first group takes a minute or two on this server, the next ones come at once; no hub job, nothing is saved.')
            : t('“{group}” from the picture: sets only these sliders to come near the body from the picture, all others stay. The first group takes a minute or two on this server, the next ones come at once; no hub job, nothing is saved.'))
            .replace('{group}', groupLabel)}
          onClick={() => picture.start(group, draft)}>{picture.running === group ? '⏳' : '🖼️'}</button>}
      </div>
      {!shaped && textured && (group === SKIN_GROUP || group === 'eyes') ? <div className="ga-hint">
        {t('The skin colour and the eyebrows come with the face texture from the picture; the eye colour stays yours.')}</div> : null}
      {fromHead ? <div className="ga-hint">{group === SKIN_GROUP
        ? t('The body takes the skin colour of the head from the picture — these sliders count with the head from the sliders.')
        : t('The head comes from the picture — these sliders count with the head from the sliders.')}</div> : null}
      {group === SKIN_GROUP ? <>
        <SkinControls shape={shape} skin={draft.skin} disabled={paintOff} onSkin={(skin) => onDraft({ ...draft, skin })} />
        <SkinGallery character={character} kind="bodies" title={t('Body skin')} skins={shape.skin_catalog.bodies} value={draft.skin.body ?? ''}
          female={female} disabled={disabled} onPick={(body) => onDraft({ ...draft, skin: { ...draft.skin, body } })}
          hint={t('Freckles, folds and nails of a real skin, in the skin tone chosen above.')} />
      </> : null}
      {group === FACE_GROUP ? <FaceTexture character={character} faces={shape.skin_catalog.faces} known={known} head={draft.head ?? null}
        face={draft.skin.face ?? ''} female={female} disabled={disabled || !!picture.running} running={picture.running}
        onHead={onHead} onTake={(part) => picture.start(part, draft)} /> : null}
      {sections.map((section) => (
      <div key={section} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {section ? <div style={{ fontWeight: 600, fontSize: 12, borderBottom: '1px solid var(--border, #30363d)' }}>{t(section)}</div> : null}
      {section === 'Eyes' ? <Swatches label={t('Eye colour')} colours={shape.skin_catalog.eyes} value={draft.skin.eyes}
        disabled={off} onPick={(eyes) => onDraft({ ...draft, skin: { ...draft.skin, eyes } })} /> : null}
      {section === 'Forehead and eyebrows' ? <Swatches label={t('Eyebrow colour')} colours={shape.skin_catalog.brows}
        value={draft.skin.brows} disabled={paintOff}
        onPick={(brows) => onDraft({ ...draft, skin: { ...draft.skin, brows } })} /> : null}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '8px 14px' }}>
        {rows.filter((s) => s.section === section).map((s) => {
          const value = valueOf(draft, s), first = valueOf(shape.start, s)
          return (
            <div key={s.key} className="ga-model3d-slider" style={{ gap: 0, fontSize: 12, minWidth: 0 }}>
              <SliderHead label={t(s.label)} shown={shownValue(s, value)} disabled={off || value === first}
                onReset={() => onDraft(withValue(draft, s, first))} />
              <input type="range" min={s.scale.length ? 0 : s.min} max={s.scale.length ? 1 : s.max}
                step={s.key === 'age' ? 0.001 : 0.01} value={positionOf(s, value)}
                disabled={off} aria-label={t(s.label)}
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

/** What a template keeps: everything but the head, which belongs to one character. */
const values = ({ phenotypes, details, skin }: ShapeValues): ShapeValues => ({ phenotypes, details, skin })

/** The templates: pick one (it fills the draft), save the shown values as an own one, delete an own one. They are
 *  shared by all characters; the character itself changes only with Save. */
function TemplateRow({ character, shape, draft, disabled, onDraft }: {
  character: string
  shape: BodyShapeInfo
  draft: ShapeValues
  disabled: boolean
  onDraft: (values: ShapeValues) => void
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
          if (mine) onDraft({ ...draft, ...values(mine) })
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
      <ConfirmDialog open={deleting && !!ownPicked} title={t('Delete template')} message={t('“{name}” is removed for every character. Characters built from it keep their body.').replace('{name}', ownPicked?.name ?? '')}
        confirmLabel={t('Delete')} danger onClose={() => setDeleting(false)}
        onConfirm={() => { if (ownPicked) void run(() => apiDelete(`${path}/${encodeURIComponent(ownPicked.id)}`), t('Template deleted')) }} />
    </div>
  )
}

/** A conversion of one part of the picture body (`body_from_picture.py`): the sliders of one group, the skin or the head.
 *  The result lands in the draft. A run that goes when the tab opens is picked up again. */
function usePictureRun(character: string, onResult: (found: NonNullable<PictureRun['result']>) => void) {
  const { t } = useI18n()
  const { toast } = useToast()
  /** The part that runs ('' = none). */
  const [running, setRunning] = useState('')
  const path = `/characters/${encodeURIComponent(character)}/base-body/shape/from-picture`
  const latest = useRef({ onResult, toast, t })
  useEffect(() => { latest.current = { onResult, toast, t } })
  useEffect(() => {
    let alive = true
    // a run that ended while this tab was closed still hands over its result, once
    void apiGet<PictureRun>(path).then((run) => {
      if (alive && run.id && run.id === sessionStorage.getItem(path)) setRunning(run.part)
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
      if (!run || run.running) { timer = window.setTimeout(() => { void poll() }, 1500); return }
      const { onResult: put, toast: say, t: tr } = latest.current
      setRunning('')
      const own = run.id === sessionStorage.getItem(path)   // another tab may have started one since
      sessionStorage.removeItem(path)
      if (!own || !run.result) { say(tr('Error') + ': ' + ((own && run.error) || tr('The run was interrupted')), 'error'); return }
      put(run.result)
      say(tr('Taken from the picture. Save to keep it.'), 'success')
    }
    timer = window.setTimeout(() => { void poll() }, 1000)
    return () => { alive = false; window.clearTimeout(timer) }
  }, [running, path])
  const start = async (part: string, { gender, age }: Record<string, number>) => {
    try {
      const run = await apiPost<PictureRun>(path, { part, gender, age })
      sessionStorage.setItem(path, run.id)
      setRunning(part)
    }
    catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') }
  }
  return { running, start: (part: string, draft: ShapeValues) => { void start(part, draft.phenotypes) } }
}

const ROW = { display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' } as const

function Choice({ label, on, title, disabled, onClick }: { label: string; on: boolean; title?: string; disabled: boolean; onClick: () => void }) {
  return (
    <button type="button" className={`ga-btn ga-btn-sm${on ? ' ga-btn-primary' : ''}`} aria-pressed={on} disabled={disabled}
      title={title} onClick={() => { if (!on) onClick() }}>{label}</button>
  )
}

interface HeadProps {
  /** The picture's head this character has, worn or not. */
  known: PictureHead | null
  /** The one the draft wears. */
  head: PictureHead | null
  /** The ready-made face of the draft, '' = none. */
  face: string
  disabled: boolean
  /** The part that is being converted ('' = none). */
  running: string
  /** The head's texture is the picture's, a ready-made one or the painted one: a face is only given without the picture's. */
  onHead: (head: PictureHead | null, face?: string) => void
  onTake: (part: string) => void
}

const worn = ({ id, colour, hair }: PictureHead, only: Pick<PictureHead, 'texture_only' | 'shape_only'> = {}): PictureHead =>
  ({ id, colour, hair, ...only })

/** Head from: Sliders | Picture. The first pick of the picture makes the head from the stored picture body; switching away
 *  and back finds the same head again. */
function HeadRow({ known, head, face, disabled, running, onHead, onTake }: HeadProps) {
  const { t } = useI18n()
  const shaped = !!head && !head.texture_only
  return (
    <div style={ROW}>
      <span>{t('Head from')}:</span>
      <Choice label={t('Sliders')} on={!shaped} disabled={disabled} onClick={() => onHead(null, face || undefined)} />
      <Choice label={running === OWN_HEAD ? t('Converting…') : t('Picture')} on={shaped} disabled={disabled}
        title={t('The head of the body from the picture, shape and texture, on this body. The first time takes about a minute on this server, no hub job.')}
        onClick={() => { if (known) onHead(worn(known)); else onTake(OWN_HEAD) }} />
      {head ? <button type="button" className="ga-btn ga-btn-sm" disabled={disabled} onClick={() => onTake(shaped ? OWN_HEAD : OWN_TEXTURE)}
        title={t('Takes the head again from the picture body as it is stored now, for example after a new mesh or face')}>
        {t('Take the head again')}</button> : null}
      {shaped && head?.hair ? <span className="ga-hint">{t('This head has its hair in the mesh. For another hairstyle take the head from a bald picture body.')}</span> : null}
    </div>
  )
}

/** What the head is painted with, on the picture's head as well as on the sliders': the painted face, the picture's or a
 *  ready-made one. */
function FaceTexture({ character, faces, female, known, head, face, disabled, running, onHead, onTake }: HeadProps & {
  character: string
  faces: ReadySkin[]
  female: boolean
}) {
  const { t } = useI18n()
  const shaped = !!head && !head.texture_only
  const textured = !!head && !head.shape_only
  const wear = (next?: string) => onHead(shaped && head ? worn(head, { shape_only: true }) : null, next)
  return (
    <>
      <div style={ROW}>
        <Choice label={t('Painted')} on={!textured && !face} disabled={disabled} onClick={() => wear()} />
        <Choice label={running === OWN_TEXTURE ? t('Converting…') : t('From the picture')} on={textured} disabled={disabled}
          title={shaped ? undefined : t('The face of the picture body on the head from the sliders; the eyes stay painted in the eye colour chosen here. The first time takes about a minute on this server, no hub job.')}
          onClick={() => {
            if (known) onHead(worn(known, shaped ? {} : { texture_only: true }))
            else onTake(shaped ? OWN_HEAD : OWN_TEXTURE)
          }} />
      </div>
      <SkinGallery character={character} kind="faces" title={t('Ready-made faces')} skins={faces} value={textured ? '' : face} female={female}
        disabled={disabled} onPick={wear}
        hint={t('A face with lips, wrinkles and skin detail in the skin tone chosen here; eyes and eyebrows stay painted.')} />
    </>
  )
}

const ORIGINS: Array<[id: string, label: string]> = [
  ['african', 'African'], ['asian', 'Asian'], ['south_asian', 'South Asian'], ['caucasian', 'European'], ['mixed', 'Mixed origin']]
const AGES: Array<[id: string, label: string]> = [['young', 'Young'], ['middleage', 'Middle-aged'], ['old', 'Old']]

/** The ready-made skins as little pictures: one block per origin, inside it one column per age. A click on the worn one takes
 *  it off. */
function SkinGallery({ character, kind, title, hint, skins, value, female, disabled, onPick }: {
  character: string
  kind: 'faces' | 'bodies'
  title: string
  hint: string
  skins: ReadySkin[]
  /** The worn one, '' = none. */
  value: string
  /** The list the gallery opens with. */
  female: boolean
  disabled: boolean
  onPick: (id?: string) => void
}) {
  const { t } = useI18n()
  const [picked, setPicked] = useState<string | null>(null)
  const gender = picked ?? skins.find((s) => s.id === value)?.gender ?? (female ? 'female' : 'male')
  const shown = skins.filter((s) => s.gender === gender)
  if (!skins.length) return null
  const [wide, high] = kind === 'faces' ? [77, 96] : [48, 48]
  const tile = (id: string, label: string, name: string, picture: ReactNode) => (
    <button key={id} type="button" className="ga-btn ga-btn-sm" aria-pressed={value === id} aria-label={name} title={name} disabled={disabled}
      onClick={() => onPick(id && id !== value ? id : undefined)}
      style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 3, padding: 4, width: wide + 14, fontSize: 11, lineHeight: 1.2,
        whiteSpace: 'normal', ...(value === id ? { outline: '2px solid var(--accent, #58a6ff)', outlineOffset: -1 } : {}) }}>
      {picture}<span>{label}</span>
    </button>
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={ROW}>
        <span style={{ fontWeight: 600, fontSize: 12 }}>{title}</span>
        <Choice label={t('Women')} on={gender === 'female'} disabled={false} onClick={() => setPicked('female')} />
        <Choice label={t('Men')} on={gender === 'male'} disabled={false} onClick={() => setPicked('male')} />
        {kind === 'bodies' ? <Choice label={t('Painted')} on={!value} disabled={disabled} onClick={() => onPick()} /> : null}
        <span className="ga-hint">{hint}</span>
      </div>
      {ORIGINS.filter(([origin]) => shown.some((s) => s.origin === origin)).map(([origin, originLabel]) => (
        <section key={origin} aria-label={t(originLabel)}>
          <div style={{ fontWeight: 600, fontSize: 12, borderBottom: '1px solid var(--border, #30363d)', marginBottom: 4 }}>{t(originLabel)}</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 18px' }}>
            {AGES.map(([age, ageLabel]) => {
              const rows = shown.filter((s) => s.origin === origin && s.age === age)
              return rows.length ? (
                <div key={age}>
                  <div className="ga-hint" style={{ fontSize: 11 }}>{t(ageLabel)}</div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                    {rows.map((s) => tile(s.id, t(s.label), `${t(originLabel)}, ${t(ageLabel)}: ${t(s.label)}`,
                      <img src={`/characters/${encodeURIComponent(character)}/base-body/shape/skins/${kind}/${encodeURIComponent(s.id)}`} alt="" loading="lazy"
                        width={wide} height={high} style={{ objectFit: 'contain', borderRadius: 4 }} />))}
                  </div>
                </div>
              ) : null
            })}
          </div>
        </section>
      ))}
    </div>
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
