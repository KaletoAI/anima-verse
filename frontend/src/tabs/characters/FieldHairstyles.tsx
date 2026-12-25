/**
 * FieldHairstyles — the character tab "Hairstyles" (plan docs/superpowers/plans/2026-11-12-unified-worn-pieces.md
 * Task 14, rebuilt in Task UI4 to the user's checklist for every character tab). Hairstyles are items: several
 * owned, one worn; the mode (`hairdeck` · `haar` · `body`) lives on the item.
 *
 * Layout (one screen, no scrolling at 1600×900):
 * - left: the owned hairstyles (GET /characters/{c}/hairstyles — worn first), one traffic light each with its
 *   reason on mouse-over, "Wear" with what the Build after it costs (`wear`: automatic → "Wear · Build 9 hub
 *   jobs", else "Wear · no job now"), "New hairstyle" (a createPortal dialog; starts nothing);
 * - the selected hairstyle (GET /characters/{c}/hair?item_id=, polled while a run goes — useGarment):
 *   - its flow head: "Run all" with the job count, skipping what is current ("Everything is current" at 0;
 *     POST …/garments/{item}/run {}); a body hairstyle's flow belongs to the Figure tab — only a link to it;
 *   - the 3D preview (the hair fitted on the plain body, "Built <time>" in its corner, framed on the head) with
 *     the settings that change it BESIDE it (HairLiveControls): placement, colour, Swing / Stiffness — each acts
 *     live while dragged (a vertex map, a colour tint, the strands' stiffness) and is saved on its own, nothing
 *     runs; the forward shift and the up/down shift (Ruling A85) each show a centimetre ruler and the shift
 *     itself in the preview while hovered;
 *   - the preview runs the game's per-strand sim on the previewed fit's strand record (`preview_strands_url`,
 *     strand-hair spec § 6.2.5, ruling H-R2): a drag turns the figure so the hair reacts, Sway / Walk / Turn /
 *     Stop beside the viewer; with Swing off, or without a record, the hair stays still and says why;
 *   - sub-tabs: Steps (one row per step: traffic light, the reason in plain words, its single button that redoes
 *     the step even when current, with its cost), Settings (mode, the text, the SAFE-Hair options, colour and
 *     placement facts) and HairDeck images (three small tiles, a click
 *     enlarges) or, for HAAR hair, HAAR variants (strand-hair spec § 6.3.4: one small tile per seed, a click
 *     enlarges; its light with the reason, the numbers on mouse-over; "In use" or "Use this — no hub job, CPU
 *     refit", which saves the pick and runs nothing).
 * HAAR without a routed backend (occasion hair_strands) says so beside Run all with a link to the routing and
 * spends nothing: Run all and the strands step are off.
 * Ruling A59: every hairstyle card has "Delete" — an in-app confirmation (createPortal) names the hairstyle, what
 * goes (the item, its generated files per group with count and size, the assembled models), the worn note with what
 * the Build after it costs, and that it cannot be undone
 * (GET …/hairstyles/{id}/delete-preview, DELETE …/hairstyles/{id}); afterwards the list reloads and the selection
 * moves to the worn hairstyle, else to none.
 * "Clean up (n)" beside "New hairstyle" appears when hairstyles are exact copies of another one (`unneeded` of the
 * list: not worn, in no outfit set, referenced nowhere, the same text, mode and settings as a kept hairstyle —
 * `hairstyle_sweep`; a hairstyle in another mode or with other settings is an alternative and never listed); its
 * confirmation names them and the one each copies, then POST …/hairstyles/cleanup removes them with their files. Such a row says "Unneeded copy". "New hairstyle" always makes a new one,
 * also for a text and mode that exist: its settings make it an alternative.
 * Without a figure the list and the settings stay, no step runs (a temporary NPC has no Hairstyles tab at all: its
 * hair is part of its body, Ruling A13b).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { STRAND_RECORD_VERSION } from '@anima/scene-render'
import type { HairStrandRecord } from '@anima/scene-render'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { UnsavedScopeProvider } from '../../lib/UnsavedScopeProvider'
import { useDiscardGuard, useRecordDraft, useUnsavedScope } from '../../lib/useDraft'
import { stampLabel } from './freshnessText'
import { GateChips, RecordNumbers, RunButton, RunStatusLine } from './GarmentSteps'
import { EMPTY_TILE, HAIRDECK_FIT_CHIPS, HAIR_STEP_LABELS, SAFEHAIR_STEP_LABELS, WARN_STYLE, flatFit, num } from './garmentStyle'
import type { GarmentRunBody } from './garmentStyle'
import { cutOverride, cutRuler, decodeRails } from './hairCut'
import type { HaarCutSource } from './hairCut'
import { HairLiveControls } from './HairLiveControls'
import { hairDrafts, hairstyleBody, hairstyleDraftOf, hairstyleSavedText } from './hairstyleDraft'
import type { HairstyleDraft } from './hairstyleDraft'
import { FigureBuildLine } from './HairstyleParts'
import {
  HAAR_NO_ROUTE, SAFEHAIR_NO_ROUTE, SAFEHAIR_OUTLINE, SAFEHAIR_WAVES, NONE_SELECTED, ROUTING_URL, afterDeleteSelection, colourTint, deleteSummary, fittedPlacement,
  haarRunCost, haarVariantRows, hairStepRows, jobsLabel, listLight, listReason, newHairstyleText, placementIdentity,
  placementMap, placementRuler, standardHairText, upRuler, strandPreviewState, variantAction, wearButton,
} from './hairstylesModel'
import type { DeletePreview, HaarPanel, Light, Vec3, VariantLight } from './hairstylesModel'
import { Model3DViewer } from './Model3DViewer'
import { StepLight, StepRowView } from './StepRows'
import { LIGHT_COLOR, PANEL } from './stepStyle'
import { RefImage } from './RefImage'
import {
  ESTIMATE_NOTE, HAIR_MODES, HAIR_MODE_HINTS, HAIR_MODE_LABELS, hairModeDisabled, hairstyleActions, hairstyleRows,
  newHairstyleDisabled, isStrandMode } from './figureModel'
import type { HairMode, Hairstyle, HairstylesPayload } from './figureModel'
import { garmentRunning, runSlot, useGarment, useGarmentRun } from './useGarment'
import type { HairInfo } from './useGarment'

/** GET …/hairstyles with the Wear estimate (Task UI4). */
type HairstyleEntry = Hairstyle & {
  wear?: { hub_jobs: number | null; automatic: boolean; note: string } | null
  due?: string[]
}
type HairstylesList = Omit<HairstylesPayload, 'hairstyles'> & {
  hairstyles: HairstyleEntry[]
  pipeline?: boolean
  auto_build?: boolean
  /** The hairstyles "Clean up" removes (`hairstyle_sweep.unneeded`). */
  unneeded?: UnneededHairstyle[]
}
/** One unneeded hairstyle: `kept` is the hairstyle it is an exact copy of (same text, mode and settings). */
type UnneededHairstyle = { item_id: string; name: string; mode: string; reason: string; kept: string }
/** GET …/hair with the Task UI4 additions. */
type HairDetail = HairInfo & {
  step_jobs?: Record<string, number>
}

const VIEWER_HEIGHT = 580
/** The "New hairstyle" dialog: description + mode (every mode the server lists as built). Create starts
 *  nothing; the new hairstyle is not worn (except a character's first one — the server decides).
 *  Ruling A54: the description opens with the standard text (`standard`, the Appearance's hair text the server
 *  would use for an empty one), editable before Create; "Reset to standard text" brings it back. Without a
 *  standard text the field stays empty and the server's message stands under it before Create. */
function NewHairstyleDialog({ character, defaultMode, built, standard, onClose, onCreated }: {
  character: string
  defaultMode: HairMode
  built: readonly string[]
  standard: string
  onClose: () => void
  onCreated: (itemId: string) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [description, setDescription] = useState(standard)
  const [startMode] = useState<HairMode>(hairModeDisabled(defaultMode, built) ? 'body' : defaultMode)
  const [mode, setMode] = useState<HairMode>(startMode)
  const [startText] = useState(standard)
  const { guard, dialog: discardDialog } = useDiscardGuard(description !== startText || mode !== startMode)
  const leave = () => { if (!posting) guard(onClose) }
  const [posting, setPosting] = useState(false)
  const reason = newHairstyleDisabled(description, mode, built)
  const field = newHairstyleText(standard, description)
  const create = async () => {
    if (reason || posting) return
    setPosting(true)
    try {
      const d = await apiPost<{ item_id: string }>(`/characters/${encodeURIComponent(character)}/hairstyles`,
        { description: description.trim(), mode })
      onCreated(d.item_id)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setPosting(false)
    }
  }
  return createPortal(<>
    <div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) leave() }}>
      <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('New hairstyle')}
        style={{ maxWidth: 560 }}>
        <div className="ga-modal-header"><h3>{t('New hairstyle')}</h3></div>
        <div className="ga-modal-body" style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 170px', gap: 10 }}>
          <div className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {t('Description')}
              <textarea className="ga-input" rows={3} value={description} disabled={posting}
                placeholder={t('e.g. shoulder-length wavy auburn hair with a side parting')}
                onChange={(e) => setDescription(e.target.value)} />
            </label>
            {field.hint ? <span className="ga-hint" role="note" style={WARN_STYLE}>{t(field.hint)}</span> : null}
            {field.fromStandard ? <span className="ga-hint">{t('Standard text from the hair in Appearance')}</span> : null}
            {field.reset ? (
              <button type="button" disabled={posting} title={standard}
                style={{ alignSelf: 'flex-start', background: 'none', border: 'none', padding: 0, cursor: 'pointer',
                  color: 'var(--accent, #58a6ff)', textDecoration: 'underline', fontSize: '0.95em' }}
                onClick={() => setDescription(standard)}>
                {t('Reset to standard text')}
              </button>
            ) : null}
          </div>
          <label className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {t('Mode')}
            <select className="ga-input" value={mode} disabled={posting} aria-label={t('Hair mode')}
              onChange={(e) => setMode(e.target.value as HairMode)}>
              {HAIR_MODES.map((m) => (
                <option key={m} value={m} disabled={!!hairModeDisabled(m, built)}>
                  {t(HAIR_MODE_LABELS[m])}{hairModeDisabled(m, built) ? ` — ${t(hairModeDisabled(m, built) || '')}` : ''}
                </option>
              ))}
            </select>
            <span className="ga-hint">{t(HAIR_MODE_HINTS[mode])}</span>
          </label>
          <span className="ga-hint" style={{ gridColumn: '1 / -1' }}>
            {t('Creating runs nothing and wears nothing — Wear it, then the Build makes it.')}
          </span>
        </div>
        <div className="ga-modal-footer" style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 4 }}>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="ga-btn" disabled={posting} onClick={leave}>{t('Cancel')}</button>
            <button type="button" className="ga-btn ga-btn-primary" disabled={!!reason || posting}
              onClick={() => { void create() }}>{t('Create')}</button>
          </div>
          {reason && !field.hint ? <span className="ga-hint">{t(reason)}</span> : null}
        </div>
      </div>
    </div>
    {discardDialog}
  </>,
    document.body,
  )
}

/** The Delete confirmation (Ruling A59): loads what the delete removes (GET …/delete-preview) and names it — the
 *  hairstyle, the files per group, the assembled models, the worn note with the Build's cost, the outfit sets, and
 *  that it cannot be undone. Delete runs DELETE …/hairstyles/{id}. */
function DeleteHairstyleDialog({ character, entry, onClose, onDeleted }: {
  character: string
  entry: { id: string; label: string }
  onClose: () => void
  onDeleted: (report: { worn: boolean; plain: boolean; deleted_files: number }) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const path = `/characters/${encodeURIComponent(character)}/hairstyles/${encodeURIComponent(entry.id)}`
  const [preview, setPreview] = useState<DeletePreview | null>(null)
  const [error, setError] = useState('')
  const [posting, setPosting] = useState(false)
  useEffect(() => {
    let gone = false
    apiGet<DeletePreview>(`${path}/delete-preview`)
      .then((p) => { if (!gone) setPreview(p) })
      .catch((e) => { if (!gone) setError((e as Error).message) })
    return () => { gone = true }
  }, [path])
  const remove = async () => {
    if (posting) return
    setPosting(true)
    try {
      onDeleted(await apiDelete<{ worn: boolean; plain: boolean; deleted_files: number }>(path))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      setPosting(false)
    }
  }
  const summary = preview ? deleteSummary(preview, t) : null
  return createPortal(
    <div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !posting) onClose() }}>
      <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('Delete hairstyle')}
        style={{ maxWidth: 560 }}>
        <div className="ga-modal-header"><h3>{t('Delete hairstyle')}</h3></div>
        <div className="ga-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 13 }}>
          <div>{t('Delete “{name}”?').replace('{name}', preview?.name || entry.label)}</div>
          {error ? <div className="ga-hint" style={WARN_STYLE}>{error}</div> : null}
          {!summary && !error ? <div className="ga-hint">{t('Loading…')}</div> : null}
          {summary ? (
            <>
              <div>
                <div className="ga-form-hint">{t('Removed')}</div>
                <ul style={{ margin: '2px 0 0', paddingLeft: 18 }}>
                  {summary.removed.map((line) => <li key={line}>{line}</li>)}
                </ul>
              </div>
              {summary.notes.map((line, i) => (
                <div key={line} className="ga-hint"
                  title={i === 0 && preview?.worn ? (preview?.estimate?.steps || []).join(' · ') || undefined
                    : undefined}
                  style={i === summary.notes.length - 1 || (preview?.worn && i === 0) ? WARN_STYLE : undefined}>
                  {line}
                </div>
              ))}
            </>
          ) : null}
        </div>
        <div className="ga-modal-footer" style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
          <button type="button" className="ga-btn" disabled={posting} onClick={onClose}>{t('Cancel')}</button>
          <button type="button" className="ga-btn ga-btn-danger" disabled={!preview || posting}
            onClick={() => { void remove() }}>{posting ? t('Deleting…') : t('Delete')}</button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

/** The "Clean up" confirmation: names every unneeded hairstyle (not worn, in no outfit set, referenced nowhere, and
 *  an exact copy — same text, mode and settings — of a hairstyle that is kept) and the one it copies. Clean up runs
 *  POST …/hairstyles/cleanup (`hairstyle_sweep.sweep`): each goes with its files, like its Delete. */
function CleanupHairstylesDialog({ character, entries, names, onClose, onDone }: {
  character: string
  entries: UnneededHairstyle[]
  names: Record<string, string>
  onClose: () => void
  onDone: (report: { removed: Array<{ deleted_files: number }>; skipped: Array<{ item_id: string; why: string }> }) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [posting, setPosting] = useState(false)
  const run = async () => {
    if (posting) return
    setPosting(true)
    try {
      onDone(await apiPost(`/characters/${encodeURIComponent(character)}/hairstyles/cleanup`, {}))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      setPosting(false)
    }
  }
  return createPortal(
    <div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !posting) onClose() }}>
      <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('Clean up hairstyles')}
        style={{ maxWidth: 560 }}>
        <div className="ga-modal-header"><h3>{t('Clean up hairstyles')}</h3></div>
        <div className="ga-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 13 }}>
          <div>{t('These hairstyles are not worn, in no outfit set and are exact copies (same text, mode and settings) of another hairstyle:')}</div>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {entries.map((e) => (
              <li key={e.item_id}>
                {e.name} <span className="ga-hint">({e.mode})</span>
                {e.kept ? <span className="ga-hint"> — {t('copy of “{name}”').replace('{name}', names[e.kept] || e.kept)}</span> : null}
              </li>
            ))}
          </ul>
          <div className="ga-hint" style={WARN_STYLE}>
            {t('Each goes with its files, like its Delete. Runs no job and no Build. This cannot be undone.')}
          </div>
        </div>
        <div className="ga-modal-footer" style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
          <button type="button" className="ga-btn" disabled={posting} onClick={onClose}>{t('Cancel')}</button>
          <button type="button" className="ga-btn ga-btn-danger" disabled={posting}
            onClick={() => { void run() }}>{posting ? t('Deleting…') : t('Clean up')}</button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

/** "No backend for occasion hair_strands — …" with the routing page as a link: HAAR spends nothing until one is set. */
function NoRouteLine({ safehair = false }: { safehair?: boolean }) {
  const { t } = useI18n()
  return (
    <span className="ga-hint" style={{ ...WARN_STYLE, display: 'inline-block' }}>
      {t(safehair ? SAFEHAIR_NO_ROUTE : HAAR_NO_ROUTE)} — <a href={ROUTING_URL} target="_blank" rel="noreferrer"
        style={{ color: 'var(--accent, #58a6ff)' }}>{t('open the routing')}</a>.{' '}
      {t('Nothing is spent until one is set.')}
    </span>
  )
}

const VARIANT_LIGHT: Record<VariantLight, Light> = { ok: 'green', bad: 'red', wait: 'grey' }

/** A SAFE-Hair hairstyle's own options (Settings sub-tab), part of the hairstyle's draft: a changed option makes the
 *  strands due. */
function SafeHairOptions({ draft, busy, onChange }: {
  draft: HairstyleDraft
  busy: boolean
  onChange: (patch: Partial<HairstyleDraft>) => void
}) {
  const { t } = useI18n()
  const select = (key: 'waves' | 'outline', label: string, hint: string, choices: Array<[string, string]>) => (
    <label className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2 }} title={t(hint)}>
      {t(label)}
      <select className="ga-input" data-testid={`safehair-${key}`} value={draft[key]} disabled={busy}
        onChange={(e) => onChange({ [key]: e.target.value })}>
        {choices.map(([id, text]) => <option key={id} value={id}>{t(text)}</option>)}
      </select>
    </label>
  )
  return (
    <>
      {select('waves', 'Waves', 'How wavy the strands come out. “As in the picture” follows the waves SAFE-Hair reads off the picture; “Straight” smooths them away; “Strong waves” exaggerates them.',
        SAFEHAIR_WAVES)}
      {select('outline', 'Outline and length', 'Whether the hair is pulled to the hair outline of the picture. Following it keeps the picture’s silhouette, but hair that leaves the picture at the bottom edge ends there. Falling freely ignores the outline: the hair comes out a few centimetres longer and calmer.',
        SAFEHAIR_OUTLINE)}
      <div className="ga-hint" style={{ gridColumn: '1 / -1' }}>
        {t('A changed option needs a new variant: 1 hub job (~25–70 s) and its CPU fit.')}
      </div>
    </>
  )
}

/** The "HAAR variants" sub-tab (strand-hair spec § 6.3.4): one small tile per seed in a 3-column grid, a click
 *  enlarges (RefImage); its light with the reason in plain words, the numbers on mouse-over; "In use", or "Use this
 *  — no hub job, CPU refit" which saves the pick (POST …/hair/haar-seed) and runs nothing — the Fit row then reads
 *  due. "Automatic" clears the pick (the best passing variant). */
function HaarVariants({ character, itemId, panel, busy, onSaved, safehair = false }: {
  character: string
  itemId: string
  panel: HaarPanel
  busy: boolean
  onSaved: () => void
  /** A SAFE-Hair hairstyle: the same panel, its own words. */
  safehair?: boolean
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [posting, setPosting] = useState(false)
  const [saved, setSaved] = useState(false)
  const rows = haarVariantRows(panel, t)
  const use = async (seed: number | null) => {
    if (posting) return
    setPosting(true)
    try {
      await apiPost(`/characters/${encodeURIComponent(character)}/hair/haar-seed`, { item_id: itemId, seed })
      setSaved(true)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setPosting(false)
      onSaved()
    }
  }
  if (!rows.length) {
    return (
      <div className="ga-hint" style={{ ...EMPTY_TILE, height: 110, padding: 12, textAlign: 'center' }}>
        {safehair ? t('No variant yet — Run all makes one from the profile picture.')
          : t('No variants yet — Run all makes {n} from the hairstyle text.').replace('{n}', String(panel.jobs))}
      </div>
    )
  }
  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
        {rows.map((r) => {
          const action = variantAction(r, t)
          const hover = [r.reason, r.numbers].filter(Boolean).join('\n')
          return (
            <div key={r.seed} style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0, padding: 4,
              borderRadius: 6, border: `1px solid ${r.inUse ? 'var(--accent, #58a6ff)' : 'var(--border, #30363d)'}` }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }} title={hover}>
                <StepLight light={VARIANT_LIGHT[r.light]} />
                <strong style={{ fontSize: 12 }}>{t('Seed')} {r.seed}</strong>
              </div>
              {r.tileUrl ? (
                <RefImage key={r.tileUrl} src={r.tileUrl} height={92} compact
                  label={`${safehair ? t('SAFE-Hair variant') : t('HAAR variant')} ${r.seed} — ${t('front | back')}`} />
              ) : (
                <div className="ga-hint" style={{ ...EMPTY_TILE, height: 92, fontSize: 10, textAlign: 'center' }}>
                  {t('No picture yet — the next fit renders it')}
                </div>
              )}
              <div className="ga-hint" title={hover} style={{ fontSize: 11, lineHeight: 1.25, overflowWrap: 'anywhere',
                color: r.light === 'bad' ? LIGHT_COLOR.red : undefined }}>
                {r.reason}
              </div>
              {action.button ? (
                <button type="button" className="ga-btn ga-btn-sm" disabled={busy || posting}
                  title={t('Saves this variant as the pick — nothing runs; the Fit row then reads due and its Re-fit applies it on the CPU (no hub job)')}
                  onClick={() => { void use(r.seed) }}>{action.label}</button>
              ) : (
                <span className="ga-hint" style={{ fontSize: 11, color: r.inUse ? LIGHT_COLOR.blue : LIGHT_COLOR.yellow }}>
                  {action.label}
                </span>
              )}
            </div>
          )
        })}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        {panel.picked !== null ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy || posting}
            title={t('Clears the pick — nothing runs; the best passing variant is used after the Re-fit (no hub job)')}
            onClick={() => { void use(null) }}>{t('Automatic')}</button>
        ) : null}
        <span className="ga-hint">
          {panel.picked !== null ? t('Picked: seed {seed}.').replace('{seed}', String(panel.picked))
            : t('Automatic: the best passing variant is used.')}
        </span>
        {saved ? <span className="ga-hint" style={{ color: LIGHT_COLOR.yellow }}>{t('Saved — Re-fit applies it (no hub job)')}</span> : null}
      </div>
      <div className="ga-hint">
        {t('Click a picture to enlarge it (front | back). The numbers are on mouse-over.')}{' '}
        {panel.next_seeds.length ? t('The HAAR strands step makes {n} more (seeds {seeds}).')
          .replace('{n}', String(panel.jobs)).replace('{seeds}', panel.next_seeds.join(', ')) : ''}
      </div>
    </>
  )
}

/** The hairstyle's text, part of its draft. */
function HairstyleText({ character, itemId, mode, text, edited, busy, onChange }: {
  character: string
  itemId: string
  mode: HairMode
  text: string
  edited: boolean
  busy: boolean
  onChange: (text: string) => void
}) {
  const { t } = useI18n()
  const [suggested, setSuggested] = useState('')
  const [describing, setDescribing] = useState(false)
  const [describeError, setDescribeError] = useState('')
  // Ruling A105: one vision LLM call writes the HAAR prompt off the profile picture into the field — saved only by Save.
  const describe = async () => {
    if (describing) return
    setDescribing(true)
    setDescribeError('')
    try {
      const d = await apiPost<{ text: string }>(
        `/characters/${encodeURIComponent(character)}/hair/describe-from-profile`, { item_id: itemId })
      onChange(d.text)
      setSuggested(d.text)
    } catch (e) {
      setDescribeError(t('No suggestion') + ': ' + (e as Error).message)
    } finally {
      setDescribing(false)
    }
  }
  const suggestion = edited && !!suggested && text === suggested
  return (
    <div style={{ gridColumn: '1 / -1', display: 'flex', flexDirection: 'column', gap: 3 }}>
      <label className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {mode === 'haar' ? t('Text (the HAAR prompt)') : t('Description')}
        <textarea className="ga-input" rows={2} value={text} disabled={busy || describing}
          onChange={(e) => onChange(e.target.value)} />
      </label>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        {mode === 'haar' ? <button type="button" className="ga-btn ga-btn-sm" data-testid="haar-describe"
          disabled={busy || describing}
          title={t('Writes the HAAR prompt from the profile picture into the field: one LLM call, no image and no hub job. Nothing is saved until you Save.')}
          onClick={() => { void describe() }}>
          {describing ? t('Describing…') : t('Describe from profile picture')}</button> : null}
        <span className="ga-hint" style={{ color: suggestion ? LIGHT_COLOR.yellow : undefined }}>
          {suggestion ? t('Suggestion from the profile picture — check it, then Save.')
            : edited && mode === 'haar'
              ? t('Saving runs nothing; then the strands are due — Run all makes 3 new variants (3 hub jobs).') : ''}
        </span>
      </div>
      {describeError ? <div className="ga-hint" role="alert" style={{ color: LIGHT_COLOR.red }}>{describeError}</div> : null}
    </div>
  )
}

/** The selected hairstyle: flow head, preview with its live settings beside it, and the sub-tabs. */
function HairstyleDetail({ character, entry, built, onChanged, onRunEnded, onOpenFigure }: {
  character: string
  entry: HairstyleEntry
  /** The modes the server lists as built (GET …/hairstyles `built_modes`). */
  built: readonly string[]
  /** A save that the plain body or the figure follows (the mode, hair in the body): the list and the Build line reload. */
  onChanged: () => void
  /** Reloads the list (a run ended, a pick or a setting was saved): no Build line, unlike `onChanged`. */
  onRunEnded: () => void
  onOpenFigure?: () => void
}) {
  const { t } = useI18n()
  const enc = encodeURIComponent(character)
  const itemId = entry.id
  const { info, error: pollError, startPoll } = useGarment<HairDetail>(
    `/characters/${enc}/hair?item_id=${encodeURIComponent(itemId)}`)
  const { feedback, start, cancel } = useGarmentRun(character, itemId, info, startPoll)
  const [sub, setSub] = useState<'steps' | 'settings' | 'images'>('steps')
  const [ruler, setRuler] = useState<'forward' | 'up' | null>(null)
  const [side, setSide] = useState(false)
  const [modeSaved, setModeSaved] = useState(0)
  const wasRunning = useRef(false)
  const runningNow = !!info && garmentRunning(info)
  useEffect(() => {
    if (wasRunning.current && !runningNow) onRunEnded()
    wasRunning.current = runningNow
  }, [runningNow, onRunEnded])
  const reload = useCallback(() => startPoll(300), [startPoll])

  const stored = useMemo(() => hairstyleDraftOf(info ?? { method: 'hairdeck' }, entry.description), [info, entry.description])
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id: info ? itemId : '',
    stored,
    save: async (changed) => {
      const d = await apiPost<{ mode: string; run?: { steps: string[]; hub_jobs: number | null; cpu_fits?: number } | null }>(
        `/characters/${enc}/hair/settings`, { ...hairstyleBody(changed), item_id: itemId })
      return { message: hairstyleSavedText(d.run, d.mode, entry.worn, t) }
    },
  })
  const saveAll = async () => {
    const modeChanged = draft.mode !== stored.mode
    if (!await save()) return
    if (modeChanged) setModeSaved((v) => v + 1)
    if (modeChanged || draft.mode === 'body') onChanged()
    else onRunEnded()
    reload()
  }
  const hd = info?.hairdeck ?? null
  const drafts = useMemo(() => hairDrafts(draft, stored, hd), [draft, stored, hd])
  const haarPanel = info?.haar ?? null
  const isHaar = isStrandMode(info?.method)
  const garment = info?.garment ?? null
  // The live previews: placement (vertex map about the fit's pivot), colour (tint), stiffness (spring frequency).
  const pivot = (hd?.placement as unknown as { pivot?: Vec3 | null } | undefined)?.pivot ?? null
  const headCapsule = info?.collision?.capsules?.find((c) => c.region === 'head')
  const halfWidth = headCapsule?.r ?? 0.08
  const fitted = hd ? fittedPlacement(hd.placement) : null
  // The HAAR Cut preview (Ruling A71): the uncut cards of the shown fit, fetched once per fit; a dragged cut is
  // cut from them with the server's rule (hairCut.ts) and replaces the hair's cards in the viewer.
  const cutUrl = isHaar ? haarPanel?.cut?.source_url ?? '' : ''
  const [cutFetch, setCutFetch] = useState<{ url: string; source: HaarCutSource | null; rails: Float32Array | null } | null>(null)
  useEffect(() => {
    if (!cutUrl) return
    let gone = false
    apiGet<HaarCutSource>(cutUrl)
      .then((source) => {
        if (gone) return
        const rails = source?.rails ? decodeRails(source.rails) : null
        const ok = !!rails && rails.length === source.cards * source.rows * 6
        setCutFetch({ url: cutUrl, source: ok ? source : null, rails: ok ? rails : null })
      })
      .catch(() => { if (!gone) setCutFetch({ url: cutUrl, source: null, rails: null }) })
    return () => { gone = true }
  }, [cutUrl])
  const cutSource = cutFetch?.url === cutUrl && cutUrl ? cutFetch : null
  const cutLive = !!cutSource?.source
  const cutAdjust = useMemo(() => {
    if (!drafts.cut || !cutSource?.source || !cutSource.rails) return null
    const o = cutOverride(cutSource.source, cutSource.rails, drafts.cut)
    return { positions: o.positions, v: o.v }
  }, [drafts.cut, cutSource])
  const meshAdjust = useMemo(() => {
    if (!hd || !info?.item_id) return null
    // HAAR hair has no placement; its colour in use is the manual one, else the named one, else the atlas white.
    const map = !isHaar && pivot && fitted && drafts.placement && !placementIdentity(fitted, drafts.placement)
      ? placementMap(pivot, fitted, drafts.placement, pivot[0], halfWidth) : null
    const shown = isHaar ? hd.colour.target || hd.colour.profile?.hex || '#ffffff'
      : hd.colour.fitted?.applied === false ? hd.colour.auto
        : hd.colour.fitted?.target || hd.colour.target || hd.colour.profile?.hex || hd.colour.auto
    const tint = drafts.colour ? colourTint(shown, drafts.colour) : null
    const cut = isHaar ? cutAdjust : null
    return map || tint || cut ? { match: `garment_hair_${info.item_id}`, map, tint, cut } : null
  }, [hd, isHaar, info?.item_id, pivot, fitted?.forward_m, fitted?.tilt_deg, fitted?.width_scale, fitted?.up_m, drafts.placement, // eslint-disable-line react-hooks/exhaustive-deps
    drafts.colour, halfWidth, cutAdjust])
  // The per-strand preview (strand-hair spec § 6.2.5): the previewed fit's record, fetched once per previewed fit
  // while Swing is on; the dragged Stiffness goes to the sim live.
  const strandState = strandPreviewState(info ?? {}, hd?.chains?.swing ?? true)
  const strandKey = strandState === 'swings' && info?.preview_strands_url
    ? `${info.preview_strands_url}|${garment?.preview_url ?? ''}` : ''
  const [strandFetch, setStrandFetch] = useState<{ key: string; record: HairStrandRecord | null } | null>(null)
  useEffect(() => {
    if (!strandKey) return
    let gone = false
    const url = strandKey.slice(0, strandKey.indexOf('|'))
    apiGet<HairStrandRecord>(url)
      .then((record) => { if (!gone) setStrandFetch({ key: strandKey, record: record?.version === STRAND_RECORD_VERSION ? record : null }) })
      .catch(() => { if (!gone) setStrandFetch({ key: strandKey, record: null }) })
    return () => { gone = true }
  }, [strandKey])
  const strandRecord = strandFetch?.key === strandKey ? strandFetch.record : null
  const strandStiffness = drafts.stiffness ?? hd?.chains?.stiffness ?? 1
  const strandHair = useMemo(() => (strandRecord ? { record: strandRecord, stiffness: strandStiffness } : null),
    [strandRecord, strandStiffness])
  const strandIssue = strandState !== 'swings' || strandRecord ? null
    : strandFetch?.key === strandKey ? t('No strand record for this fit — the hair stays still.')
      : t('Loading the strands…')
  const hairlineY = hd?.placement.fitted?.hairline_y ?? (pivot ? pivot[1] + 0.04 : null)
  const polylines = useMemo(() => {
    if (isHaar && drafts.cut && cutSource?.source && cutSource.rails) {
      const lines = cutRuler(cutSource.source, cutSource.rails, drafts.cut)
      return lines.length ? lines : undefined
    }
    if (!ruler || !pivot || hairlineY === null) return undefined
    if (ruler === 'up') {
      // the up/down ruler stands beside the head at the hairline; the cyan shift is the dragged value
      return upRuler(pivot[0] + halfWidth + 0.03, hairlineY - (fitted?.up_m ?? 0), pivot[2] + 0.06,
        drafts.placement?.up_m ?? fitted?.up_m ?? 0)
    }
    return placementRuler(pivot, pivot[0] + halfWidth + 0.03, hairlineY,
      drafts.placement?.forward_m ?? fitted?.forward_m ?? 0)
  }, [ruler, pivot, hairlineY, halfWidth, drafts.placement?.forward_m, drafts.placement?.up_m, fitted?.forward_m,
    fitted?.up_m, isHaar, drafts.cut, cutSource])
  const focus = useMemo(() => (pivot ? { center: [pivot[0], pivot[1] - 0.04, pivot[2] - 0.02] as Vec3,
    radius: 0.24, side } : null), [pivot, side])

  // A failed poll keeps the shown state and polls on; it only says so, with the error as the hover.
  const pollNote = pollError
    ? <span className="ga-hint" title={pollError}>{t('Could not refresh — retrying')}</span> : null
  if (!info) return <div className="ga-hint">{t('Loading…')}{pollNote ? <> {pollNote}</> : null}</div>
  if (!info.humanoid) return <div className="ga-hint">{t('Hairstyles are for humanoid characters only.')}</div>

  const mode: HairMode = (HAIR_MODES as string[]).includes(info.method) ? info.method as HairMode : 'hairdeck'
  const running = garmentRunning(info)
  const busy = saving || feedback.pending !== null || running
  /** A run takes the saved values: it waits for the Save. */
  const unsaved = dirty ? t('Save or discard your edits first') : ''
  const when = (s: string | null | undefined) => stampLabel(s)
  const rows = hairStepRows(info, t, when)
  const actions = hairstyleActions(mode, info.run, t)
  const onRun = (body: GarmentRunBody, slot?: string) => { void start(body, slot) }
  const title = `${entry.name || entry.id} · ${t(HAIR_MODE_LABELS[mode])}`
  // HAAR without a routed backend: the strands cannot be made — said beside Run all, nothing is spent.
  const strand = isStrandMode(mode)
  const safehair = mode === 'safehair'
  const noRoute = strand && haarPanel?.route?.routed === false
  const strandsDue = !!info.run?.steps.includes('haar')
  const haarCost = strand ? haarRunCost(info.run, t, mode) : ''
  const fitted3d = mode === 'hairdeck' || strand
  const preview = fitted3d && garment?.preview_url ? (
    <Model3DViewer key={garment.preview_url} url={garment.preview_url} format="glb" height={VIEWER_HEIGHT}
      sideToolbar subject="figure" freshness={garment.preview_freshness} builtAt={garment.preview_built_at}
      alphaCutoff={info.alpha_cutoff} collision={info.collision} meshAdjust={meshAdjust} polylines={polylines} focus={focus}
      strandHair={strandHair}
      strandNote={strandState === 'swing_off' ? t('Swing is off — the hair stays still.') : strandIssue || undefined}
      motionToolbar={hd ? (
        <HairLiveControls mode={strand ? 'haar' : 'hairdeck'} hd={hd} draft={draft} stored={stored} onChange={set}
          info={info} busy={busy || !info.pipeline} previewSwings={strandState} strandIssue={strandIssue}
          cutPanel={isHaar ? haarPanel?.cut ?? null : null} cutLive={cutLive}
          onRuler={setRuler} />
      ) : undefined} />
  ) : mode === 'body' && info.plain && info.body_url ? (
    <Model3DViewer key={info.body_url} url={info.body_url} format="glb" height={VIEWER_HEIGHT}
      builtAt={info.body_built_at} subject="figure" />
  ) : (
    <div style={{ display: 'flex', gap: 14, alignItems: 'flex-start' }}>
      <div className="ga-hint" style={{ ...EMPTY_TILE, flex: '0 1 440px', height: VIEWER_HEIGHT, padding: 16,
        textAlign: 'center' }}>
        {!info.pipeline && fitted3d ? t('No 3D preview — no figure.')
          : mode === 'hairdeck'
            ? t('No fitted hair yet — Run all makes it ({cost}).').replace('{cost}', jobsLabel(info.run?.hub_jobs ?? null, t))
            : strand
              ? (noRoute && strandsDue ? t('No fitted hair yet — nothing can be made until a backend is routed (see above).')
                : t('No fitted hair yet — Run all makes it ({cost}).').replace('{cost}', haarCost || jobsLabel(info.run?.hub_jobs ?? null, t)))
              : t('The plain body is rendered with this hair when it is worn and built — the Figure tab’s Build makes it.')}
      </div>
      {fitted3d && hd && info.pipeline ? (
        <aside className="ga-model3d-toolbar" style={{ flex: '0 0 220px' }}>
          <HairLiveControls mode={strand ? 'haar' : 'hairdeck'} hd={hd} draft={draft} stored={stored} onChange={set}
            info={info} busy={busy} previewSwings="no_preview" cutPanel={isHaar ? haarPanel?.cut ?? null : null}
            onRuler={setRuler} />
        </aside>
      ) : null}
    </div>
  )

  const fit = garment?.steps.fit
  const fitRecord = fit && fit.status !== 'missing' ? fit.metrics : null
  const hairdeckRow = rows.find((r) => r.id === 'hairdeck')
  const fitRow = rows.find((r) => r.id === 'fit')

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
      {/* The flow head: what this hairstyle is, its Run all with the count (or the tab its flow belongs to). */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', minHeight: 30 }}>
        <strong style={{ fontSize: 14 }}>{title}</strong>
        {entry.worn ? <span className="ga-hint">{t('Worn')}</span> : null}
        {pollNote}
        {actions.runAll && info.pipeline ? (
          <>
            <RunButton feedback={feedback} slot="all" primary
              disabled={busy || dirty || !garment || actions.runAll.disabled || (noRoute && strandsDue)}
              title={unsaved || [t('Runs every step that is missing or out of date, in order, and skips what is current'),
                haarCost || info.run?.note || ''].filter(Boolean).join(' — ')}
              onClick={() => onRun({}, 'all')} label={actions.runAll.label} />
            {haarCost && !(noRoute && strandsDue) ? <span className="ga-hint">{haarCost}</span> : null}
            {noRoute && strandsDue ? <NoRouteLine safehair={safehair} /> : null}
            {info.run?.hub_jobs && !(noRoute && strandsDue) ? <span className="ga-hint">{t(ESTIMATE_NOTE)}</span> : null}
          </>
        ) : null}
        {mode === 'body' ? (
          <span className="ga-hint">{t('Its flow is the Figure tab’s Build.')}</span>
        ) : null}
        {mode === 'body' && onOpenFigure ? (
          <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenFigure}>{t('Open Figure tab')}</button>
        ) : null}
        {fitted3d && garment?.preview_url ? (
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
            <button type="button" className={`ga-btn ga-btn-sm${side ? '' : ' ga-btn-primary'}`}
              onClick={() => setSide(false)}>{t('Front view')}</button>
            <button type="button" className={`ga-btn ga-btn-sm${side ? ' ga-btn-primary' : ''}`}
              title={t('Forward shift and tilt read best from the side')}
              onClick={() => setSide(true)}>{t('Side view')}</button>
          </span>
        ) : null}
      </div>
      <DetailToolbar inline dirty={dirty} saving={saving} disabled={running} onDiscard={discard}
        saveDisabled={!draft.text.trim() && draft.text !== stored.text} onSave={() => { void saveAll() }} />
      {!info.pipeline ? (
        <div className="ga-hint" style={WARN_STYLE}>{t('No figure — the hairstyles are not built.')}</div>
      ) : null}
      {fitted3d ? (
        <RunStatusLine garment={garment} feedback={feedback} stepLabels={safehair ? SAFEHAIR_STEP_LABELS : HAIR_STEP_LABELS} bare
          onCancel={() => { void cancel() }} />
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 680px) minmax(300px, 1fr)', gap: 14,
        alignItems: 'start' }}>
        <div className="ga-model3d-fit" style={{ minWidth: 0 }}>{preview}</div>
        <div style={PANEL}>
          <nav className="ga-subtabs" style={{ margin: 0 }}>
            {(['steps', 'settings', ...(fitted3d ? ['images'] as const : [])] as const).map((id) => (
              <button key={id} type="button" className={`ga-btn ga-btn-sm${sub === id ? ' ga-btn-primary' : ''}`}
                onClick={() => setSub(id)}>
                {id === 'steps' ? t('Steps') : id === 'settings' ? t('Settings')
                  : safehair ? t('SAFE-Hair variants') : mode === 'haar' ? t('HAAR variants') : t('HairDeck images')}
              </button>
            ))}
          </nav>

          {sub === 'steps' ? (
            <>
              {rows.map((row) => (
                <StepRowView key={row.id} row={row}>
                  {row.button ? (
                    <div>
                      <RunButton feedback={feedback} slot={runSlot({ step: row.id })}
                        disabled={busy || dirty || !!row.button.disabled}
                        title={unsaved || row.button.disabled || (row.id === 'haar'
                          ? (safehair ? t('Asks SAFE-Hair for another variant (the older ones stay), then fits it on the CPU — {cost}')
                            : t('Asks HAAR for the next {n} seeds (the older variants stay), then fits them on the CPU — {cost}'))
                            .replace('{n}', String(haarPanel?.jobs ?? 3)).replace('{cost}', haarRunCost(
                              { steps: ['haar', 'fit'], hub_jobs: haarPanel?.jobs ?? 3, cpu_fits: haarPanel?.jobs ?? 3 }, t, mode))
                          : t('Redoes this step even when it is current'))}
                        onClick={() => onRun(row.id === 'hairdeck' || row.id === 'haar'
                          ? { step: row.id, force: true, chain: true } : { step: 'fit', force: true })}
                        label={row.button.label} />
                    </div>
                  ) : null}
                  {row.id === 'fit' && fitRecord && mode === 'hairdeck' ? (
                    <GateChips specs={HAIRDECK_FIT_CHIPS} record={fitRecord} limits={info.limits?.hairdeck_fit} />
                  ) : null}
                </StepRowView>
              ))}
              {hairdeckRow && fitRow && hd?.attempts.length ? (
                <details>
                  <summary className="ga-hint" style={{ cursor: 'pointer' }}>
                    {t('Refused fit attempts')} ({hd.attempts.length})
                  </summary>
                  {hd.attempts.map((g, i) => (
                    <RecordNumbers key={i} label={`${t('Attempt')} ${num(g.attempt) ?? i + 1}`} record={flatFit(g)} />
                  ))}
                </details>
              ) : null}
            </>
          ) : sub === 'settings' ? (
            <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', gap: '8px 12px' }}>
              <label className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}
                title={t(HAIR_MODE_HINTS[draft.mode as HairMode]) || undefined}>
                {t('Mode')}
                <select className="ga-input" value={draft.mode} disabled={saving || running} aria-label={t('Hair mode')}
                  onChange={(e) => set({ mode: e.target.value })}>
                  {HAIR_MODES.map((m) => (
                    <option key={m} value={m} disabled={!!hairModeDisabled(m, built)}>
                      {t(HAIR_MODE_LABELS[m])}{hairModeDisabled(m, built) ? ` — ${t(hairModeDisabled(m, built) || '')}` : ''}
                    </option>
                  ))}
                </select>
              </label>
              <div className="ga-hint" style={{ alignSelf: 'end' }}>{t(HAIR_MODE_HINTS[draft.mode as HairMode])}</div>
              {modeSaved && entry.worn ? (
                <div style={{ gridColumn: '1 / -1' }}><FigureBuildLine character={character} version={modeSaved} /></div>
              ) : null}
              <HairstyleText key={itemId} character={character} itemId={itemId} mode={mode} text={draft.text}
                edited={draft.text !== stored.text} busy={busy} onChange={(text) => set({ text })} />
              {safehair && haarPanel?.options ? <SafeHairOptions draft={draft} busy={busy} onChange={set} /> : null}
              {hd && strand ? (
                <>
                  <div className="ga-hint">
                    <span className="ga-form-hint">{t('Colour')}</span><br />
                    {hd.colour.target ? `${t('Manual')} ${hd.colour.target}`
                      : hd.colour.profile ? `${t('Automatic')}: ${t('Profile colour')} (${hd.colour.profile.name})`
                        : safehair ? `${t('Automatic')}: ${t('The hair colour read off the picture')}`
                          : `${t('Automatic')}: ${t('None named — the cards stay plain')}`}
                  </div>
                  <div className="ga-hint">
                    <span className="ga-form-hint">{t('Variant in use')}</span><br />
                    {haarPanel?.in_use != null ? `${t('Seed')} ${haarPanel.in_use}`
                      : garment?.preview_url ? (safehair ? t('None of this picture and these options yet — the preview shows the hair made before')
                        : t('None of this text yet — the preview shows the hair made before'))
                        : t('No fit yet')}
                    {haarPanel?.picked != null ? ` · ${t('picked')}` : ` · ${t('automatic')}`}
                  </div>
                  <div className="ga-hint" style={{ gridColumn: '1 / -1' }}>
                    {safehair ? t('Colour and motion sit beside the preview: they act while dragged. SAFE-Hair hair has no placement — its strands are fitted to the head and its hairline is set to the face.')
                      : t('Colour and motion sit beside the preview: they act while dragged. HAAR hair has no placement — its strands are fitted to the head.')}
                  </div>
                </>
              ) : hd ? (
                <>
                  <div className="ga-hint" title={hd.colour.auto ? `${t("HairDeck's own")} ${hd.colour.auto}` : undefined}>
                    <span className="ga-form-hint">{t('Colour')}</span><br />
                    {hd.colour.target ? `${t('Manual')} ${hd.colour.target}`
                      : hd.colour.profile ? `${t('Automatic')}: ${t('Profile colour')} (${hd.colour.profile.name})`
                        : `${t('Automatic')}: ${t("HairDeck's own")}`}
                    {hd.colour.fitted?.delta_e_before != null
                      ? ` · ΔE ${hd.colour.fitted.delta_e_before} → ${hd.colour.fitted.delta_e_after ?? '–'}` : ''}
                  </div>
                  <div className="ga-hint">
                    <span className="ga-form-hint">{t('Last fit')}</span><br />
                    {hd.placement.fitted && hd.placement.fitted.forward_m !== null
                      ? `${(hd.placement.fitted.forward_m * 1000).toFixed(1)} mm · ${t('Up / down')} ${((hd.placement.fitted.up_m ?? 0) * 1000).toFixed(1)} mm · ${(hd.placement.fitted.tilt_deg ?? 0).toFixed(1)}° · ${(hd.placement.fitted.width_scale ?? 1).toFixed(2)}×`
                      : t('No fit yet')}
                    {hd.placement.fitted?.hairline_y != null
                      ? ` · ${t('Hairline')} ${hd.placement.fitted.hairline_y.toFixed(3)} m` : ''}
                  </div>
                  <div className="ga-hint" style={{ gridColumn: '1 / -1' }}>
                    {t('Placement, colour and motion sit beside the preview: they act while dragged.')}
                  </div>
                </>
              ) : null}
            </div>
          ) : strand ? (
            haarPanel ? (
              <HaarVariants character={character} itemId={itemId} panel={haarPanel} busy={busy || !info.pipeline}
                safehair={safehair} onSaved={() => { reload(); onRunEnded() }} />
            ) : <div className="ga-hint">{t('Loading…')}</div>
          ) : hd ? (
            <>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 6 }}>
                {([['input', hd.input_source === 'beard_free' ? 'Input (beard removed)' : 'Input (profile picture)'],
                  ['prep', 'Prepared'], ['model_input', 'Model input']] as const).map(([key, label]) => {
                  const img = hd.images[key]
                  return (
                    <div key={key} style={{ minWidth: 0 }}>
                      <div className="ga-hint">{t(label)}</div>
                      {img ? <RefImage key={img.url} src={img.url} height={110} label={t(label)} meta={img} compact />
                        : <div className="ga-hint" style={{ ...EMPTY_TILE, height: 110 }}>
                          {key === 'input' ? t('No profile picture') : t('No render yet')}
                        </div>}
                    </div>
                  )
                })}
              </div>
              <div className="ga-hint">{t('Click a picture to enlarge it.')}</div>
              {hd.notes.length ? <div className="ga-hint">{t('Notes')}: {hd.notes.join(' · ')}</div> : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}

export function FieldHairstyles({ character, onOpenFigure }: {
  character: string
  /** Opens the Figure tab (the Build, the figure with every worn piece). */
  onOpenFigure?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const enc = encodeURIComponent(character)
  const [list, setList] = useState<HairstylesList | null>(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState('')
  const [dialog, setDialog] = useState(false)
  const [deleting, setDeleting] = useState<{ id: string; label: string } | null>(null)
  const [cleaning, setCleaning] = useState(false)
  const [posting, setPosting] = useState(false)
  // Bumped by every Wear / mode change: the Build line shows (and reloads).
  const [changed, setChanged] = useState(0)
  const { scope, guard, dialog: leaveDialog } = useUnsavedScope()

  const load = useCallback(async (): Promise<HairstylesList | null> => {
    try {
      const next = await apiGet<HairstylesList>(`/characters/${enc}/hairstyles`)
      setList(next)
      setError('')
      return next
    } catch (e) {
      setError((e as Error).message)
      return null
    }
  }, [enc])
  useEffect(() => { void load() }, [load])
  const reloadList = useCallback(() => { void load() }, [load])

  const wear = useCallback(async (id: string) => {
    if (posting) return
    setPosting(true)
    try {
      await apiPost(`/characters/${enc}/hairstyles/${encodeURIComponent(id)}/wear`, {})
      setChanged((v) => v + 1)
      await load()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setPosting(false)
    }
  }, [enc, load, posting, t, toast])

  if (error) return <div className="ga-hint" style={WARN_STYLE}>{error}</div>
  if (!list) return <div className="ga-hint">{t('Loading…')}</div>

  const wornId = list.hairstyles.find((h) => h.worn)?.id || ''
  const rows = hairstyleRows(list.hairstyles, wornId, t) as Array<HairstyleEntry & { label: string }>
  const current = selected === NONE_SELECTED ? null : rows.find((h) => h.id === selected) || rows[0] || null
  /** The detail is mounted per hairstyle: another one drops the text typed there. */
  const select = (id: string) => { if (id !== current?.id) guard(() => setSelected(id)) }
  const unneeded = list.unneeded || []
  const unneededIds = new Set(unneeded.map((u) => u.item_id))
  const rowNames = Object.fromEntries(rows.map((h) => [h.id, h.label]))

  return (
    <div style={{ display: 'grid', gridTemplateColumns: '230px minmax(0, 1fr)', gap: 16, alignItems: 'start',
      fontSize: 13 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span className="ga-fieldset-title" style={{ margin: 0 }}>{t('Hairstyles')}</span>
          {unneeded.length ? (
            <button type="button" className="ga-btn ga-btn-sm" style={{ marginLeft: 'auto' }} disabled={posting}
              title={t('Removes the hairstyles that are exact copies of another one — asks first')}
              onClick={() => setCleaning(true)}>
              {t('Clean up ({n})').replace('{n}', String(unneeded.length))}
            </button>
          ) : null}
          <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" style={unneeded.length ? undefined : { marginLeft: 'auto' }}
            title={t('Creating runs nothing and wears nothing — Wear it, then the Build makes it.')}
            onClick={() => guard(() => setDialog(true))}>
            {t('New hairstyle')}
          </button>
        </div>
        {!rows.length ? (
          <div className="ga-hint">{list.pipeline === false
            ? t('No hairstyle yet. Without a figure a hairstyle stays a description.')
            : t('No hairstyle yet — the Build makes the first one from the Appearance text, or create one.')}</div>
        ) : null}
        {rows.map((h) => {
          const light = listLight(h.freshness?.state, h.mode, h.due)
          const reason = listReason(h.freshness, h.due, t, h.mode)
          const wearBtn = wearButton(h.wear, t)
          return (
            <div key={h.id} role="button" tabIndex={0}
              onClick={() => select(h.id)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') select(h.id) }}
              title={[h.description, reason ? `${t('Status')}: ${reason}` : ''].filter(Boolean).join('\n')}
              style={{
                display: 'flex', flexDirection: 'column', gap: 3, padding: '6px 8px', borderRadius: 6, cursor: 'pointer',
                borderLeft: `3px solid ${h.worn ? 'var(--accent, #58a6ff)' : 'rgba(255,255,255,0.18)'}`,
                background: current?.id === h.id ? 'rgba(120,170,255,0.16)' : 'rgba(255,255,255,0.04)',
              }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                <StepLight light={light} />
                <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {h.label}
                </span>
                <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" disabled={posting}
                  title={t('Deletes this hairstyle with its files — asks first')}
                  onClick={(e) => { e.stopPropagation(); setDeleting({ id: h.id, label: h.label }) }}>
                  {t('Delete')}
                </button>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.8em' }}>
                <span className="ga-hint" style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap' }}>
                  {[h.worn ? t('Worn') : '', h.plain ? t('Plain body') : '', unneededIds.has(h.id) ? t('Unneeded copy') : '',
                    reason].filter(Boolean).join(' · ')}
                </span>
                {!h.worn ? (
                  <button type="button" className="ga-btn ga-btn-sm" disabled={posting}
                    title={wearBtn.title}
                    onClick={(e) => {
                      e.stopPropagation()
                      // The worn one moves to the top; the shown one, and what is typed there, stays.
                      if (current) setSelected(current.id)
                      void wear(h.id)
                    }}>
                    {wearBtn.label}
                  </button>
                ) : null}
              </div>
            </div>
          )
        })}
        {changed > 0 ? <FigureBuildLine character={character} version={changed} /> : null}
      </div>
      <div style={{ minWidth: 0 }}>
        {current ? (
          <UnsavedScopeProvider scope={scope}>
            <HairstyleDetail key={current.id} character={character} entry={current} built={list.built_modes || HAIR_MODES}
              onOpenFigure={onOpenFigure}
              onChanged={() => { setChanged((v) => v + 1); void load() }} onRunEnded={reloadList} />
          </UnsavedScopeProvider>
        ) : (
          <div className="ga-hint" style={{ ...EMPTY_TILE, height: 200, padding: 16 }}>
            {rows.length ? t('No hairstyle is worn — pick one from the list.')
              : t('Create a hairstyle with “New hairstyle” — creating runs nothing.')}
          </div>
        )}
      </div>
      {leaveDialog}
      {dialog ? (
        <NewHairstyleDialog character={character} defaultMode={list.default_mode} built={list.built_modes || HAIR_MODES}
          standard={standardHairText(list)} onClose={() => setDialog(false)}
          onCreated={(id) => { setDialog(false); setSelected(id); void load() }} />
      ) : null}
      {cleaning ? (
        <CleanupHairstylesDialog character={character} entries={unneeded} names={rowNames}
          onClose={() => setCleaning(false)}
          onDone={(report) => {
            setCleaning(false)
            const files = report.removed.reduce((n, r) => n + (r.deleted_files || 0), 0)
            toast(t('{n} hairstyle(s) removed, {files} file(s).').replace('{n}', String(report.removed.length))
              .replace('{files}', String(files)), 'success')
            if (report.skipped.length) {
              toast(t('Kept for now: {list}').replace('{list}',
                report.skipped.map((s) => `${rowNames[s.item_id] || s.item_id} (${s.why})`).join('; ')), 'info')
            }
            void load().then((next) => setSelected(afterDeleteSelection(next)))
          }} />
      ) : null}
      {deleting ? (
        <DeleteHairstyleDialog character={character} entry={deleting} onClose={() => setDeleting(null)}
          onDeleted={(report) => {
            setDeleting(null)
            toast(t('Hairstyle deleted — {files} removed.').replace('{files}',
              report.deleted_files === 1 ? t('1 file') : t('{n} files').replace('{n}', String(report.deleted_files))),
            'success')
            if (report.worn || report.plain) setChanged((v) => v + 1)
            void load().then((next) => setSelected(afterDeleteSelection(next)))
          }} />
      ) : null}
    </div>
  )
}
