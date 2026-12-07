/**
 * FootwearSteps — the shoe source of a footwear piece (kind `footwear`,
 * method `shoe`) in the Wardrobe's Mesh steps dialog (WardrobeGarment),
 * rows 1–5 of spec § 9.2 (docs/superpowers/specs/2026-11-10-footwear-rigid-shoes-design.md):
 *
 *   1. Item image — the inventory item image, read-only (edited in the Items
 *      tab), and its upscaled copy; a Lanczos-only upscale is a visible hint;
 *   2. Empty shoe — one empty shoe in side view, always an image edit of
 *      the item image: thumbnail, gate icon, the refused attempts,
 *      Regenerate (1 image job, shared by every wearer);
 *   3. Cut-out — local;
 *   4. Mesh — a small 3D preview of the shoe alone with the insole (green)
 *      and topline (orange) overlay and, on a boot, the tube slabs' rings
 *      (blue, an open slab red), Regenerate (1 mesh job, shared by every
 *      wearer);
 *   5. Insole — local: pitch, heel seat, heel rise, insole cover, on a boot
 *      the shaft (class, collar height, shaft top, closed share, cap removed),
 *      and the type gates;
 *   6. Fit — per body (the base body, then the current body shape when it
 *      is stored — Ruling A67, never older shapes): scale, width applied / needed, extension and
 *      slimming needed per side, lift, the collar above the ankle, on a boot
 *      the split (height per side, band, the four nodes) and the shaft chips,
 *      the fit gate chips; Re-fit (local, no hub job) and the width cap slider
 *      1.00–1.10, which saves on release and runs nothing (Task UI2, rule R3: the fit is then due).
 *
 * Boots: docs/superpowers/specs/2026-11-11-footwear-boots-mens-design.md § 15.
 *
 * Everything comes from `garment_footwear.info` (GET
 * /characters/{n}/garments/{item}); every limit from the panel's `limits`
 * (`_garment_limits("footwear")`), every freshness from the server. The
 * shoe source belongs to the ITEM: a Regenerate posts `{step, force: true}`
 * to the existing run route and is shared by every wearer. The cell parts
 * (step label, gate icon, attempt thumbnails, run button and marks) are the
 * clothing grid's own (GarmentStepGrid / GarmentSteps).
 *
 * A step that is not accepted says why, distinctly: "Refused (gate)" — its
 * gates refused the result; "Failed (backend)" — the backend failed, with
 * the backend's own words; "Waiting — retry later" — the backend was busy or
 * media generation is off.
 *
 * "Accept anyway" (2026-11-25): a step its gates refused (empty shoe, mesh, insole) can be accepted by the user after
 * an in-app confirmation (POST …/footwear/steps/{step}/accept, spends no job; the chain goes on from it on the CPU —
 * after the empty shoe the mesh is due, one mesh job). The step then reads "Accepted by you" with the refusal's
 * reasons kept beside it, and "Undo accept" brings the refusal back (…/unaccept). A refusal recorded by an older
 * analysis version is measured again first (``remeasured``): passed, nothing is accepted and the chain goes on.
 */
import { Fragment, useEffect, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { clockSettings, formatDateTime, useClockSettings } from '../../lib/clockFormat'
import { FreshnessBadge } from './FreshnessBadge'
import { GateChips, RunBadge, RunButton } from './GarmentSteps'
import { AttemptThumbs, GateIcon, StepLabel } from './GarmentStepGrid'
import { ERROR_STYLE, FOOTWEAR_STEP_LABELS, WARN_STYLE, num, upscaleText } from './garmentStyle'
import type { ChipSpec, GarmentLimits, GarmentRunBody } from './garmentStyle'
import { MeshJobFetch } from './MeshJobFetch'
import { MeshRegenerateDialog } from './MeshRegenerateDialog'
import { Model3DViewer } from './Model3DViewer'
import { RefImage } from './RefImage'
import { FOOTWEAR_STEPS, runMark, runSlot } from './useGarment'
import type { FootwearFitRow, FootwearInfo, FootwearStepInfo, RunFeedback } from './useGarment'

const THUMB_H = 112
const THUMB_W = 112

/** Overlay colours of the mesh preview. */
const INSOLE_COLOR = '#3fb950'
const TOPLINE_COLOR = '#f0883e'
/** The third overlay colour: a boot's tube slabs (their measured extent); a slab without a closed ring in red. */
const SLAB_COLOR = '#58a6ff'
const SLAB_OPEN_COLOR = '#f85149'

/** What each step makes and what a Regenerate costs (step name tooltips). */
const STEP_HELP: Record<string, string> = {
  source: 'Item image: the inventory item image, read-only here (it is edited in the Items tab), upscaled when it is small. One shoe source per item, shared by every wearer.',
  empty: 'Empty shoe: one empty shoe in side view, made by an image edit of the item image. Regenerate: 1 image job, shared by every wearer; the later steps run again.',
  cutout: 'Cut-out: the empty shoe cut out and squared as the mesh input — local, no hub job.',
  mesh: 'Mesh: a 3D mesh of the shoe alone, built from the cut-out. Regenerate: 1 mesh job, shared by every wearer; the insole is measured again.',
  insole: "Insole: the shoe mesh measured on the CPU — pitch, heel seat, heel rise, insole cover, a boot's shaft, whether the shoe is open (sandal, slide, strap shoe) and the type gates. Local, no hub job.",
  fit: "Fit: the shoe source placed on this wearer's foot on the CPU — one scale per pair, the foot extended onto the insole, the root lifted by the heel; a boot is split at the wearer's ankle into a rigid foot part and a shaft that follows the shin; an open shoe is fitted around the bare foot, which stays visible. One fit per body. Local, no hub job.",
}

const STATUS_TEXT: Record<FootwearStepInfo['status'], string> = {
  accepted: 'Accepted',
  refused: 'Refused (gate)',
  failed: 'Failed (backend)',
  waiting: 'Waiting — retry later',
  missing: 'Not made yet',
}

/** The pill of a step that is not accepted: its colour and tooltip. */
const PILL: Partial<Record<FootwearStepInfo['status'], { color: string; title: string }>> = {
  refused: { color: 'var(--danger, #f85149)', title: 'The gates refused the result' },
  failed: { color: 'var(--danger, #f85149)', title: 'The backend failed — not a verdict about the shoe' },
  waiting: { color: 'var(--warning, #d29922)', title: 'The backend was busy or media generation is off — the run is tried again later' },
}

// Record keys: footwear_gates.empty_gate / MESH_GATES, footwear_insole.INSOLE_GATES.
const EMPTY_CHIPS: ChipSpec[] = [
  { key: 'single_share', label: 'Largest part', scale: 100, unit: '%', digits: 1 },
  { key: 'aspect', label: 'Side-view aspect', scale: 1, unit: '', digits: 2 },
  { key: 'iou_below_topline', label: 'Match with the item image below the topline', scale: 100, unit: '%', digits: 1 },
]

const MESH_CHIPS: ChipSpec[] = [
  { key: 'component_share', label: 'Component share', scale: 100, unit: '%', digits: 1 },
  { key: 'mesh_iou', label: 'Side silhouette match', scale: 100, unit: '%', digits: 1 },
]

// Gate keys: footwear_fit.FIT_GATES, then the body-cut gates footwear_cut.CUT_GATES the fit step runs and
// records under the same `gates` (record gates {value, limit, ok, gating}).
const FIT_CHIPS: ChipSpec[] = [
  { key: 'ball_placement_mm', label: 'Ball placement', scale: 1, unit: 'mm', digits: 1 },
  { key: 'lift_asymmetry_mm', label: 'Lift asymmetry', scale: 1, unit: 'mm', digits: 1 },
  { key: 'stand_floor_mm', label: 'Sole above the floor (stand)', scale: 1, unit: 'mm', digits: 1 },
  { key: 'slim_needed', label: 'Slimming needed', scale: 100, unit: '%', digits: 1 },
  // A closed shoe (footwear_fit.CLOSED_GATES): the forepart in front of the toes — a shoe made long for a low toe box.
  { key: 'toe_front', label: 'Shoe in front of the toes', scale: 100, unit: '%', digits: 1 },
  // A split fit (a boot) adds footwear_fit.SHAFT_GATES; the stretch and (fit version 12) the push are recorded, not
  // gated (`gating` false): under the collar the body is cut away, the push reads a leg that is not served.
  { key: 'shaft_push_p95_m', label: 'Shaft push at the collar (p95)', scale: 1000, unit: 'mm', digits: 1 },
  { key: 'shaft_push_max_m', label: 'Shaft push at the collar (max)', scale: 1000, unit: 'mm', digits: 1 },
  { key: 'shaft_inside_share', label: 'Collar inside the leg', scale: 100, unit: '%', digits: 2 },
  { key: 'seam_gap_p95_mm', label: 'Seam gap at the ankle', scale: 1, unit: 'mm', digits: 2 },
  { key: 'seam_stretch_max', label: 'Seam stretch at ±25°', scale: 1, unit: '×', digits: 1 },
  { key: 'shaft_leg_follow_deg', label: 'Shaft follows the shin', scale: 1, unit: '°', digits: 2 },
  // The knee edge (footwear_fit step 10): the collar under the knee after the clip, and how much was clipped off.
  { key: 'knee_margin_m', label: 'Knee margin', scale: 100, unit: 'cm', digits: 1 },
  { key: 'shaft_clip_m', label: 'Clipped under the knee', scale: 1000, unit: 'mm', digits: 1 },
  { key: 'deep_outside', label: 'Foot outside the shoe (cut)', scale: 100, unit: '%', digits: 2 },
  { key: 'visible_poke', label: 'Foot poking through (cut)', scale: 100, unit: '%', digits: 2 },
  { key: 'throat_ledge_p95_mm', label: 'Throat ledge (cut)', scale: 1, unit: 'mm', digits: 1 },
  { key: 'toe_conform_m', label: 'Toe conform (cut)', scale: 1000, unit: 'mm', digits: 1 },
  // Skin seen through the shoe from the four sides (footwear_cut.skin_seen): a hole of the mesh, a heel out of the counter.
  { key: 'skin_seen_mm2', label: 'Skin seen through the shoe (cut)', scale: 1, unit: 'mm²', digits: 0 },
  // The shoe's inside (lining, insole) seen from outside through its own wall (footwear_cut.inside_seen, fit version 24).
  { key: 'inside_seen_mm2', label: 'Shoe inside seen through its wall (cut)', scale: 1, unit: 'mm²', digits: 0 },
  // An open shoe (A189, footwear_fit.OPEN_GATES): the body is not cut, so it carries these instead of the cut gates.
  { key: 'strap_inside_share', label: 'Straps inside the skin', scale: 100, unit: '%', digits: 2 },
  { key: 'strap_push_max_mm', label: 'Straps pushed off the foot (max)', scale: 1, unit: 'mm', digits: 1 },
  { key: 'sole_cover', label: 'Foot on the sole', scale: 100, unit: '%', digits: 1 },
  { key: 'sole_sink_mm', label: 'Foot sunk into the sole (p95)', scale: 1, unit: 'mm', digits: 1 },
  // A split fit only (footwear_cut.SHAFT_CUT_GATES, cut version 5): the leg is cut away under the collar and its
  // edge pulled into the boot's opening; the poke reads that edge against the opening, None without one. Cut
  // version 6 reads the same edge at ±25° ankle flex (out through the wall or up out of the rim).
  { key: 'shaft_poke', label: 'Leg edge outside the opening (cut)', scale: 100, unit: '%', digits: 2 },
  { key: 'collar_conform_m', label: 'Leg pulled into the collar (cut)', scale: 1000, unit: 'mm', digits: 1 },
  { key: 'collar_flex_poke', label: 'Leg edge out of the rim at ±25° flex (cut)', scale: 100, unit: '%', digits: 2 },
]

const FIT_STATUS_TEXT: Record<FootwearFitRow['status'], string> = {
  accepted: 'Fitted',
  stale: 'Out of date',
  outdated: 'Out of date',
  refused: 'Refused (gate)',
  missing: 'Not fitted yet',
}

/** The width cap slider's range (`footwear_fit.WIDTH_CAP_MIN` .. `WIDTH_CAP`). */
const CAP_MIN = 1.0
const CAP_MAX = 1.1

const INSOLE_CHIPS: ChipSpec[] = [
  { key: 'insole_cover', label: 'Insole cover', scale: 100, unit: '%', digits: 1 },
  // A closed shoe: its vamp and its opening. An open shoe (A189, footwear_insole.OPEN_GATES) carries the two below.
  { key: 'vamp_cover', label: 'Vamp cover (closed shoe)', scale: 100, unit: '%', digits: 1 },
  { key: 'opening_share', label: 'Opening (solid mesh)', scale: 100, unit: '%', digits: 1 },
  { key: 'strap_share', label: 'Straps above the sole', scale: 100, unit: '%', digits: 1 },
  { key: 'insole_step', label: 'Insole jump (solid mesh)', scale: 100, unit: '% L', digits: 1 },
  // footwear_insole.SHAFT_GATES — a boot only (a shoe carries neither value).
  { key: 'shaft_closed_share', label: 'Shaft closed share', scale: 100, unit: '%', digits: 1 },
  { key: 'overknee', label: 'Collar height (over-knee limit)', scale: 100, unit: 'cm', digits: 1 },
]

/** The shaft classes of footwear_insole.SHAFT_CLASS_M. */
const SHAFT_CLASS_TEXT: Record<string, string> = {
  ankle: 'Ankle boot',
  knee: 'Knee-high boot',
  overknee: 'Over-knee boot',
}

/** What accepting a refused step anyway leads to (the confirm dialog's message). */
const ACCEPT_NEXT: Record<string, string> = {
  empty: 'The refused empty shoe becomes the input of the cut-out and the mesh. Nothing is spent now; the mesh is then due (1 mesh job).',
  mesh: 'The refused mesh is used as it is: the insole is measured and the shoe fitted on the CPU, 0 hub jobs. The gates still judge the fit.',
  insole: "The refused insole analysis is used as it is: the shoe is fitted on the CPU, 0 hub jobs, and the fit's own gates judge the result.",
}
/** The step that runs after an acceptance (CPU only); empty: nothing runs (the mesh would be a hub job). */
const ACCEPT_RUN: Record<string, string | null> = { empty: null, mesh: 'insole', insole: 'fit' }

/** "Accept anyway" / "Accepted by you" + "Undo accept" of one source step (module docstring). */
function StepAcceptAnyway({ character, itemId, step, label, s, busy, onRun, onChanged }: {
  character: string
  itemId: string
  step: string
  label: string
  s: FootwearStepInfo | undefined
  busy: boolean
  onRun: (body: GarmentRunBody, slot?: string) => void
  onChanged?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [ask, setAsk] = useState(false)
  const [working, setWorking] = useState(false)
  if (!s || !s.acceptable || !character) return null
  const accepted = !!s.user_accepted
  if (s.status !== 'refused' && !accepted) return null
  const url = `/characters/${encodeURIComponent(character)}/garments/${encodeURIComponent(itemId)}/footwear/steps/${step}`
  const call = async (action: 'accept' | 'unaccept') => {
    setWorking(true)
    try {
      const res = await apiPost<{ remeasured?: boolean; user_accepted?: unknown }>(`${url}/${action}`, {})
      // A refusal of an older analysis is measured again first: passed, there was nothing left to accept.
      const passed = action === 'accept' && !!res?.remeasured && !res?.user_accepted
      toast(action !== 'accept' ? `${label}: ${t('Acceptance undone — the refusal is back')}`
        : passed ? `${label}: ${t('Measured again under the current analysis — its gates accept it')}`
          : `${label}: ${t('Accepted by you')} · ${t('nothing spent')}`, 'success')
      const next = ACCEPT_RUN[step]
      if (action === 'accept' && next) {
        onRun(next === 'fit' ? { step: 'fit', force: true, chain: true } : { step: next, chain: true },
          runSlot({ step: next }))
      }
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setWorking(false)
      onChanged?.()
    }
  }
  const reasons = accepted ? (s.user_accepted?.reasons || []) : (s.gates?.reasons || [])
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }} data-footwear-accept-anyway={step}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        {accepted ? (
          <>
            <span className="ga-run-badge" style={{ borderColor: 'var(--success, #3fb950)', color: 'var(--success, #3fb950)' }}
              title={t('Its gates refused this result; you accepted it anyway')}>
              {t('Accepted by you')}
            </span>
            {s.user_accepted?.carried ? (
              <span className="ga-hint">{t('carried over: the same refusal, no worse')}</span>
            ) : null}
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy || working}
              onClick={() => { void call('unaccept') }}
              title={t('The refusal is back; the later steps and the fits made from them go')}>
              {t('Undo accept')}
            </button>
          </>
        ) : (
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy || working} onClick={() => setAsk(true)}
            title={t('Use this refused result anyway — nothing is spent')}>
            {t('Accept anyway…')}
          </button>
        )}
      </div>
      {reasons.length ? (
        <span style={accepted ? WARN_STYLE : ERROR_STYLE} title={t('Why its gates refused it')}>
          {`${accepted ? t('Refused by its gates') + ': ' : ''}${reasons.join('; ')}`}
        </span>
      ) : null}
      <ConfirmDialog open={ask} title={`${t('Accept anyway')} · ${label}`}
        message={`${t(ACCEPT_NEXT[step] || '')} ${t('You can undo it.')}`}
        confirmLabel={t('Accept anyway')}
        onConfirm={() => { setAsk(false); void call('accept') }} onClose={() => setAsk(false)}>
        {reasons.length ? <div className="ga-hint">{`${t('Why its gates refused it')}: ${reasons.join('; ')}`}</div> : null}
      </ConfirmDialog>
    </div>
  )
}

export function FootwearSteps({ info, limits, busy, feedback, onRun, onWidthCap, meshFetchUrl = null,
  meshBackendsUrl = null, onMeshFetched, character = '', itemId = '', onChanged }: {
  /** The wearer and item (the "Accept anyway" routes); '' hides those buttons. */
  character?: string
  itemId?: string
  /** After an accept / undo: poll the panel again. */
  onChanged?: () => void
  info: FootwearInfo
  limits: GarmentLimits
  busy: boolean
  feedback?: RunFeedback
  onRun: (body: GarmentRunBody, slot?: string) => void
  /** Save the width cap (null = back to the default) — saved only, nothing runs; the caller posts. */
  onWidthCap: (cap: number | null) => void
  /** "Fetch finished job…" on the mesh row (MeshJobFetch): its POST url, null hides it. */
  meshFetchUrl?: string | null
  /** A187: the mesh Regenerate dialog's backend choices (`GET …/mesh-backends`). */
  meshBackendsUrl?: string | null
  /** The mesh record changed through a fetched job: reload the panel. */
  onMeshFetched?: () => void
}) {
  useClockSettings()
  const { t } = useI18n()
  // The slider's draft while it is dragged; saved on release (one fit, not one per step).
  const [capDraft, setCapDraft] = useState(info.width_cap)
  const [pickMesh, setPickMesh] = useState(false)
  useEffect(() => { setCapDraft(info.width_cap) }, [info.width_cap])
  const { steps } = info
  const order = FOOTWEAR_STEPS as readonly string[]
  const label = (step: string) => t(FOOTWEAR_STEP_LABELS[step] || step)
  const when = (s?: { created_at?: string | null }) => (s?.created_at ? formatDateTime(s.created_at, clockSettings()) : '')
  const stateLines = (step: string, s: FootwearStepInfo | undefined) => [
    label(step),
    t(STATUS_TEXT[s?.status || 'missing']),
    s?.backend || '',
    when(s),
    s?.error ? `${t('Error')}: ${s.error}` : '',
  ].filter(Boolean)
  /** The status word beside a step's numbers ('' when a pill says it). */
  const status = (s: FootwearStepInfo | undefined) => (s && PILL[s.status] ? '' : t(STATUS_TEXT[s?.status || 'missing']))
  const meta = (s: FootwearStepInfo | undefined) => ({ model: s?.backend || null, created_at: s?.created_at, freshness: s?.freshness })

  /** The status pills of a step: refused (gate) / failed (backend) / waiting, the run mark of this panel's own run. */
  const pills = (step: string, s: FootwearStepInfo | undefined): ReactNode => {
    const pill = s ? PILL[s.status] : undefined
    return (
      <>
        {s && pill ? (
          <span className="ga-run-badge" title={[t(pill.title), s.error || ''].filter(Boolean).join(' — ')}
            style={{ borderColor: pill.color, color: pill.color }}>
            {t(STATUS_TEXT[s.status])}
          </span>
        ) : null}
        <RunBadge mark={runMark(feedback, info, order, step)} />
      </>
    )
  }

  /** The cause of a failed or waiting step, visible (a refusal's reasons are in the gate icon). */
  const cause = (s: FootwearStepInfo | undefined): ReactNode => (
    s && (s.status === 'failed' || s.status === 'waiting') && s.error
      ? <span style={s.status === 'failed' ? ERROR_STYLE : WARN_STYLE}>{s.error}</span>
      : null
  )

  /** The outline of a step this panel's own run targets (queued / running / redone / starting). */
  const ring = (step: string): CSSProperties | undefined => {
    const mark = runMark(feedback, info, order, step)
    const color = mark === 'redo' ? 'var(--warning, #d29922)' : mark || feedback?.pending === runSlot({ step })
      ? 'var(--accent, #6aa9ff)' : null
    return color ? { outline: `2px solid ${color}`, outlineOffset: -1 } : undefined
  }

  const cell = (children: ReactNode, step: string) => (
    <div className="ga-step-grid-cell" style={ring(step)}>{children}</div>
  )

  const thumb = (url: string | null | undefined, alt: string, s?: FootwearStepInfo) => (url
    ? <RefImage key={url} src={url} width={THUMB_W} height={THUMB_H} label={alt} meta={s ? meta(s) : null} compact />
    : <div className="ga-step-grid-empty" title={t('No render yet')}>{t('No render yet')}</div>)

  // ── 1. Item image ──
  const source = steps.source
  const sm = source?.metrics || {}
  const upscale = source?.upscale
  const lanczos = String(upscale?.status || '') === 'lanczos'
  const sizes = num(sm.item_width) != null && num(sm.width) != null
    ? `${sm.item_width}×${sm.item_height} → ${sm.width}×${sm.height} px` : ''
  const sourceRow = cell(
    <>
      {thumb(info.item_image_url, `${label('source')} · ${t('Inventory')}`)}
      {source?.url ? thumb(source.url, `${label('source')} · ${t('Upscaled')}`, source) : null}
      <div className="ga-step-grid-side">
        <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
          {pills('source', source)}
        </div>
        <span>{[status(source), sizes, when(source)].filter(Boolean).join(' · ')}</span>
        {upscale && !lanczos ? <span>{upscaleText(upscale, t)}</span> : null}
        {lanczos ? (
          <span style={WARN_STYLE} title={upscale?.reason ? String(upscale.reason) : undefined}>
            {t('No upscaler reachable — enlarged with Lanczos only')}
          </span>
        ) : null}
        <a href="#/items" className="ga-btn ga-btn-sm" title={t('The item image is part of the item — change it in the Items tab')}>
          {t('Edit in the Items tab')}
        </a>
      </div>
    </>, 'source')

  // ── 2. Empty shoe ──
  const empty = steps.empty
  const emptyBlocked = steps.source?.status !== 'accepted' ? t('Run the previous step first') : undefined
  const emptyAttempts = (empty?.attempts || [])
    .filter((a) => a.url)
    .map((a) => ({ attempt: a.attempt, url: a.url as string, gate: { ...a.gates, ok: a.ok ?? a.gates?.ok } }))
  const emptyErrors = (empty?.attempts || []).filter((a) => a.error)
    .map((a) => `${t('Attempt')} ${a.attempt}: ${a.error}`)
  const emptyRow = cell(
    <>
      {thumb(empty?.url, label('empty'), empty)}
      <div className="ga-step-grid-side">
        <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
          {empty && empty.status !== 'missing' ? (
            <GateIcon specs={EMPTY_CHIPS} record={empty.gates} limits={limits.empty}
              extra={[...stateLines('empty', empty), ...emptyErrors]} />
          ) : null}
          {pills('empty', empty)}
        </div>
        {cause(empty)}
        <RunButton
          feedback={feedback}
          slot={runSlot({ step: 'empty' })}
          disabled={busy || !!emptyBlocked}
          title={emptyBlocked || t('1 image job, shared by every wearer')}
          ariaLabel={`${empty?.url ? t('Regenerate') : t('Generate')} · ${label('empty')}`}
          label={empty?.url ? t('Regenerate') : t('Generate')}
          onClick={() => onRun({ step: 'empty', force: true, chain: true })}
        />
        <AttemptThumbs attempts={emptyAttempts} label={label('empty')} chips={EMPTY_CHIPS} limits={limits.empty}
          view="side" />
        <StepAcceptAnyway character={character} itemId={itemId || info.item_id} step="empty" label={label('empty')}
          s={empty} busy={busy} onRun={onRun} onChanged={onChanged} />
      </div>
    </>, 'empty')

  // ── 3. Cut-out ──
  const cutout = steps.cutout
  const side = num(cutout?.metrics?.side)
  const cutoutRow = cell(
    <>
      {thumb(cutout?.url, label('cutout'), cutout)}
      <div className="ga-step-grid-side">
        <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
          {pills('cutout', cutout)}
        </div>
        <span>{[status(cutout), side ? `${t('Square side')} ${side} px` : '',
          when(cutout)].filter(Boolean).join(' · ')}</span>
        <span>{t('Local, no hub job')}</span>
      </div>
    </>, 'cutout')

  // ── 4. Mesh ──
  const mesh = steps.mesh
  const meshBlocked = steps.cutout?.status !== 'accepted' ? t('Run the previous step first') : undefined
  const mm = mesh?.metrics || {}
  const meshText = [
    status(mesh),
    num(mm.tris_raw) != null && num(mm.tris_prepared) != null
      ? `${t('Triangles')} ${mm.tris_raw.toLocaleString()} → ${mm.tris_prepared.toLocaleString()}` : '',
    mesh?.backend || '',
    when(mesh),
  ].filter(Boolean).join(' · ')
  // The mesh passed its own checks but the insole step refused it (no insole found, a solid or hollow mesh): the
  // mesh is what has to be made again — said on the mesh row, whose pill alone reads "Accepted".
  const insoleRefused = mesh?.status === 'accepted' && steps.insole?.status === 'refused'
  const meshAttempts = (mesh?.attempts || []).map((a, i) => `${t('Attempt')} ${num(a.attempt) ?? i + 1}: ${
    a.error || (a.gates?.reasons || []).join('; ') || (a.ok ? t('Accepted') : '–')}`)
  const overlay = info.insole?.overlay
  const slabs = overlay?.slabs || []
  const openSlabs = slabs.some((r) => !r.closed)
  const polylines = [
    ...(overlay?.insole?.length ? [{ points: overlay.insole, color: INSOLE_COLOR }] : []),
    ...(overlay?.topline?.length ? [{ points: overlay.topline, color: TOPLINE_COLOR }] : []),
    ...slabs.map((r) => ({ points: r.points, color: r.closed ? SLAB_COLOR : SLAB_OPEN_COLOR })),
  ]
  const swatch = (color: string) => (
    <span aria-hidden style={{ display: 'inline-block', width: 14, height: 3, background: color, verticalAlign: 'middle', marginRight: 4 }} />
  )
  const meshRow = (
    <div className="ga-step-grid-row" style={{ flexDirection: 'column', alignItems: 'stretch', ...ring('mesh') }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        {mesh && mesh.status !== 'missing' ? (
          <GateIcon specs={MESH_CHIPS} record={mesh.gates} limits={limits.mesh}
            extra={[meshText, ...meshAttempts]} />
        ) : null}
        {pills('mesh', mesh)}
        <span className="ga-hint" style={{ minWidth: 0 }}>{meshText}</span>
        {cause(mesh)}
        <RunButton
          feedback={feedback}
          slot={runSlot({ step: 'mesh' })}
          disabled={busy || !!meshBlocked}
          title={meshBlocked || t('1 mesh job, shared by every wearer')}
          ariaLabel={`${mesh?.url ? t('Regenerate') : t('Generate')} · ${label('mesh')}`}
          label={mesh?.url ? t('Regenerate') : t('Generate')}
          onClick={() => setPickMesh(true)}
        />
        <MeshRegenerateDialog open={pickMesh} url={meshBackendsUrl}
          title={`${mesh?.url ? t('Regenerate') : t('Generate')} · ${label('mesh')}`}
          onClose={() => setPickMesh(false)}
          onConfirm={(backend) => {
            setPickMesh(false)
            onRun({ step: 'mesh', force: true, chain: true, ...(backend ? { backend } : {}) }, runSlot({ step: 'mesh' }))
          }} />
        <MeshJobFetch url={meshBlocked ? null : meshFetchUrl} disabled={busy} onDone={() => onMeshFetched?.()} />
      </div>
      <StepAcceptAnyway character={character} itemId={itemId || info.item_id} step="mesh" label={label('mesh')}
        s={mesh} busy={busy} onRun={onRun} onChanged={onChanged} />
      {insoleRefused ? (
        <span style={WARN_STYLE} data-footwear-mesh-refused-by="insole">
          {t('This mesh passed its own checks, but the Insole step refused it — no fit can be made from it. Regenerate the mesh (1 mesh job), or accept the insole anyway.')}
        </span>
      ) : null}
      {info.mesh_url ? (
        <>
          <Model3DViewer key={info.mesh_url} url={info.mesh_url} format="glb" height={260}
            freshness={mesh?.freshness} polylines={polylines} builtAt={info.mesh_built_at} />
          {polylines.length ? (
            <div className="ga-hint" style={{ display: 'flex', gap: 12 }}>
              <span>{swatch(INSOLE_COLOR)}{t('Insole')}</span>
              <span>{swatch(TOPLINE_COLOR)}{t('Topline')}</span>
              {slabs.length ? <span>{swatch(SLAB_COLOR)}{t('Shaft slabs')}</span> : null}
              {openSlabs ? <span>{swatch(SLAB_OPEN_COLOR)}{t('Open slab')}</span> : null}
            </div>
          ) : null}
        </>
      ) : (
        <div className="ga-step-grid-empty" style={{ width: '100%', height: 60 }}>{t('No mesh yet')}</div>
      )}
    </div>
  )

  // ── 5. Insole ──
  const insoleStep = steps.insole
  const nominal = info.insole?.nominal
  // Signed: a shod root can DESCEND (a bare body standing heel-up in its rest pose put into a flat shoe) — the
  // minus is the typographic one, as the chips print it.
  const cm = (v: number | null | undefined) => (num(v) != null ? `${((v as number) * 100).toFixed(1).replace('-', '−')} cm` : '–')
  const deg = (v: number | null | undefined) => (num(v) != null ? `${(v as number).toFixed(1)}°` : '–')
  const insoleGates = insoleStep && insoleStep.status !== 'missing' ? insoleStep.gates : null
  const cover = num(insoleGates?.insole_cover)
  const refusal = insoleGates && typeof (insoleGates as { refusal?: unknown }).refusal === 'string'
    ? String((insoleGates as { refusal?: unknown }).refusal) : ''
  const shaft = info.insole?.shaft
  const share = (v: number | null | undefined) => (num(v) != null ? `${((v as number) * 100).toFixed(1)} %` : '–')
  const insoleRow = cell(
    <div className="ga-step-grid-side" style={{ flex: '1 1 auto' }}>
      <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
        {insoleGates ? (
          <GateIcon specs={INSOLE_CHIPS} record={insoleGates} limits={limits.insole}
            extra={stateLines('insole', insoleStep)} />
        ) : null}
        {pills('insole', insoleStep)}
        {insoleStep && insoleStep.status !== 'missing' ? <FreshnessBadge freshness={insoleStep.freshness} compact /> : null}
        <span>{[status(insoleStep), when(insoleStep)].filter(Boolean).join(' · ')}</span>
      </div>
      {nominal ? (
        <span title={t('Per-item numbers at a nominal shoe length of 26 cm')}>
          {[
            `${t('Pitch')} ${deg(nominal.pitch_deg)}`,
            `${t('Heel seat')} ${cm(nominal.heel_seat_h_m)}`,
            `${t('Heel rise')} ${cm(nominal.heel_rise_m)}`,
            `${t('Insole cover')} ${cover != null ? `${(cover * 100).toFixed(1)} %` : '–'}`,
          ].join(' · ')}
        </span>
      ) : null}
      {info.insole?.kind === 'open' ? (
        <span title={t('An open shoe is fitted around the bare foot: the sole under it, the straps pushed off the skin. The foot is not hidden or cut — toes and heel stay visible.')}>
          {[
            t('Open shoe'),
            info.insole.open?.toe_open ? t('open toes') : '',
            info.insole.open?.heel_open ? t('open heel') : '',
          ].filter(Boolean).join(' · ')}
        </span>
      ) : null}
      {info.insole?.solid ? (
        <span title={t('The mesh has no hollow inside: the insole is placed 2.5 cm above the shoe underside. Only for flat shoes; heeled shoes need a hollow mesh.')}>
          {t('Solid mesh — underside used as sole')}
        </span>
      ) : null}
      {shaft ? (
        <span title={t('The boot shaft at a nominal shoe length of 26 cm: collar height above the heel seat, the top closed tube slab above the ground')}>
          {[
            t(SHAFT_CLASS_TEXT[shaft.class] || shaft.class),
            `${t('Collar height')} ${cm(shaft.collar_h_m)}`,
            `${t('Shaft top')} ${cm(shaft.top_m)}`,
            `${t('Closed share')} ${share(shaft.closed_share)} (${t('{n} of {m} slabs')
              .replace('{n}', String(shaft.slabs_closed)).replace('{m}', String(shaft.slabs))})`,
            `${t('Cap removed')} ${t('{n} faces').replace('{n}', String(num(shaft.cap_removed) ?? 0))}`,
          ].join(' · ')}
        </span>
      ) : null}
      {insoleGates ? (
        <>
          <span>{t('Type gates')}:</span>
          <GateChips specs={INSOLE_CHIPS} record={insoleGates} limits={limits.insole} />
        </>
      ) : null}
      {refusal ? <span style={ERROR_STYLE}>{t(refusal)}</span> : null}
      <StepAcceptAnyway character={character} itemId={itemId || info.item_id} step="insole" label={label('insole')}
        s={insoleStep} busy={busy} onRun={onRun} onChanged={onChanged} />
      <span>{t('Local, no hub job')}</span>
    </div>, 'insole')

  // ── 6. Fit (per body) ──
  const sourceReady = steps.mesh?.status === 'accepted' && steps.insole?.status === 'accepted'
  const fitTitle = `${t('Re-fit')}: ${t('local, no hub job')}`
  const mmText = (v: number | null) => (v != null ? `${v.toFixed(0)} mm` : '–')
  const pair = (m: Record<string, number>, key: string, f: (v: number) => string) => {
    const l = num(m[`${key}_left`])
    const r = num(m[`${key}_right`])
    return l == null && r == null ? '' : `L ${l != null ? f(l) : '–'} · R ${r != null ? f(r) : '–'}`
  }
  /** The fit gates as the chips read them: the values flat, the limits of the gates that refuse a fit
   *  (a recorded-only gate shows as "Reported, not gated"). */
  const fitChips = (row: FootwearFitRow) => {
    const record = Object.fromEntries(Object.entries(row.gates || {}).map(([k, g]) => [k, g?.value ?? null]))
    const gating = Object.fromEntries(Object.entries(limits.fit || {})
      .filter(([k]) => row.gates?.[k]?.gating !== false))
    return { record, gating }
  }
  const fitBody = (row: FootwearFitRow) => {
    const m = row.metrics || {}
    // Ruling A67: the base body and the current body only (the server lists no older body shape).
    const label = row.base ? t('Base body') : t('Current body')
    const fitted = row.status !== 'missing' && row.status !== 'refused'
    const numbers = fitted ? [
      num(m.k_m_per_unit) != null ? `${t('Scale')} ${m.k_m_per_unit.toFixed(3)} m/unit` : '',
      num(m.length_m) != null ? `${t('Shoe length')} ${cm(m.length_m)}` : '',
      num(m.width_factor) != null
        ? `${t('Width')} ×${m.width_factor.toFixed(2)} ${t('applied')} · ${t('needed')} ${
          pair(m, 'width_needed', (v) => `×${v.toFixed(2)}`)}` : '',
      `${t('Foot extension')} ${pair(m, 'extension_deg', (v) => `${v.toFixed(1).replace('-', '−')}°`)}`,
    ].filter((x) => x && !x.endsWith(' ')) : []
    const liftM = fitted ? num(m.root_lift_m) : null
    const toeRoom = fitted ? `${t('Toe room')} ${pair(m, 'toe_room_mm', (v) => mmText(v))}` : ''
    // fit version 13–16: a shoe without a shaft may be widened past the slider's ×1.10; a closed toe box is
    // raised only on a second try (Ruling 15i), after the hidden forefoot is slimmed (d383da7e)
    const widened = fitted && (num(m.width_factor) ?? 0) > CAP_MAX + 1e-6
    const raised = fitted && (num(m.height_factor) ?? 1) > 1 + 1e-6
    const parts: ReactNode[] = [
      ...numbers,
      widened || raised ? (
        <span key="widened" className="ga-run-badge"
          title={t("The mesher guesses a shoe's size from one picture: a shoe without a shaft is widened to the wearer's foot, up to ×{cap}. Only a closed toe box is also raised, and only as a second try when the first fit is refused: up to ×1.5 high, after the hidden forefoot is slimmed. The sole and heel stay.")
            .replace('{cap}', (num(m.width_cap_applied) ?? 1.65).toFixed(2))}>
          {t('Fitted to the foot')} ×{(num(m.width_factor) ?? 1).toFixed(2)} {t('wide')}
          {raised ? ` · ×${m.height_factor.toFixed(2)} ${t('high')}` : ''}
        </span>
      ) : null,
      liftM != null ? (
        <span key="lift"
          title={liftM < 0 ? t('The root descends: this body stands heel-up in its rest pose') : undefined}>
          {t('Lift')} {cm(liftM)}
        </span>
      ) : null,
      toeRoom.endsWith(' ') ? null : toeRoom,
    ].filter((x) => x !== null && x !== '')
    // A189: nothing slims the bare foot under an open shoe
    const slim = fitted && !row.open ? pair(m, 'slim_needed', (v) => `${(v * 100).toFixed(1)} %`) : ''
    const openFit = fitted ? row.open : null
    const split = fitted ? row.split : null
    const sideNum = (key: 'y_m' | 'collar_above_ankle_mm', f: (v: number) => string) => {
      const l = num(split?.sides?.left?.[key])
      const r = num(split?.sides?.right?.[key])
      return l == null && r == null ? '' : `L ${l != null ? f(l) : '–'} · R ${r != null ? f(r) : '–'}`
    }
    const collar = sideNum('collar_above_ankle_mm', (v) => `${v.toFixed(0).replace('-', '−')} mm`)
    const nodes = split?.is_boot
      ? (['left', 'right'] as const).map((s) => {
        const parts = split.sides?.[s]?.parts || {}
        return `${s === 'left' ? 'L' : 'R'} ${num(parts.foot) ?? '–'} + ${num(parts.shaft) ?? '–'}`
      }).join(' · ') : ''
    const chips = fitChips(row)
    const pill = row.status === 'refused' ? PILL.refused : undefined
    const blocked = !row.body_id ? t('No base model yet') : !sourceReady ? t('Run the previous step first') : undefined
    return (
      <div key={row.body_id || 'base'} style={{ display: 'flex', flexDirection: 'column', gap: 2,
        padding: '4px 6px', borderRadius: 6, border: '1px solid var(--border, #30363d)' }}>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
          <strong title={row.body_id || undefined}>{label}</strong>
          {pill ? (
            <span className="ga-run-badge" title={[t(pill.title), row.error || ''].filter(Boolean).join(' — ')}
              style={{ borderColor: pill.color, color: pill.color }}>{t(FIT_STATUS_TEXT[row.status])}</span>
          ) : row.status === 'stale' || row.status === 'outdated'
            ? <FreshnessBadge freshness={row.freshness} compact />
            : <span>{t(FIT_STATUS_TEXT[row.status])}</span>}
          {row.base ? <RunBadge mark={runMark(feedback, info, order, 'fit')} /> : null}
          <span className="ga-hint">{when(row)}</span>
          {row.base ? (
            <RunButton
              feedback={feedback}
              slot={runSlot({ step: 'fit' })}
              disabled={busy || !!blocked}
              title={blocked || fitTitle}
              ariaLabel={`${t('Re-fit')} · ${label}`}
              label={t('Re-fit')}
              onClick={() => onRun({ step: 'fit', force: true, chain: true })}
            />
          ) : null}
        </div>
        {parts.length ? (
          <span>{parts.map((part, i) => <Fragment key={i}>{i ? ' · ' : ''}{part}</Fragment>)}</span>
        ) : null}
        {openFit ? (
          <span title={t('An open shoe is fitted around the bare foot: the sole is widened until the foot stands on it, the upper is raised over the foot and the straps are pushed off the skin. The body is not cut — toes and heel stay visible.')}>
            {[
              t('Open shoe — the bare foot stays visible'),
              num(openFit.widened) != null && (openFit.widened as number) > 1 + 1e-6
                ? `${t('Sole widened')} ×${(openFit.widened as number).toFixed(2)}` : '',
              num(openFit.height_factor) != null && (openFit.height_factor as number) > 1 + 1e-6
                ? `${t('Upper raised')} ×${(openFit.height_factor as number).toFixed(2)}` : '',
              num(openFit.strap_gap_mm) != null
                ? `${t('Strap off the skin (median)')} ${(openFit.strap_gap_mm as number).toFixed(0)} mm` : '',
            ].filter(Boolean).join(' · ')}
          </span>
        ) : null}
        {slim ? (
          <span title={t('Share of the ball width the forefoot slimming must take off — not applied yet')}>
            {t('Slimming needed')} {slim}
          </span>
        ) : null}
        {collar ? (
          <span title={t("The shoe's topline above the wearer's ankle; more than {mm} mm makes it a boot, split at the ankle")
            .replace('{mm}', String(Math.round((num(split?.margin_m) ?? 0.01) * 1000)))}>
            {t('Collar above the ankle')} {collar}
          </span>
        ) : null}
        {split?.is_boot ? (
          <span title={t("Split at the wearer's ankle: a rigid foot part below the band, a shaft above it that follows the shin; the band blends the two")}>
            {[
              `${t('Split height')} ${sideNum('y_m', (v) => cm(v))}`,
              num(split.band_m) != null ? `${t('Band')} ±${cm(split.band_m)}` : '',
              row.shaft?.class ? t(SHAFT_CLASS_TEXT[row.shaft.class] || row.shaft.class) : '',
              (num(row.shaft?.clip_m) ?? 0) > 0
                ? `${t('Clipped under the knee')} ${((row.shaft?.clip_m as number) * 1000).toFixed(1)} mm` : '',
            ].filter(Boolean).join(' · ')}
          </span>
        ) : null}
        {nodes ? (
          <span title={t('Four nodes per pair: per side the foot part and the shaft (triangles each)')}>
            {t('Nodes foot + shaft')} {nodes}
          </span>
        ) : null}
        {row.status === 'refused' && row.error ? <span style={ERROR_STYLE}>{row.error}</span> : null}
        {!row.base && row.status === 'missing'
          ? <span className="ga-hint">{t('Fitted on this body when the outfit model is assembled')}</span> : null}
        {fitted ? <GateChips specs={FIT_CHIPS} record={chips.record} limits={chips.gating} /> : null}
      </div>
    )
  }
  const capChanged = Math.abs(capDraft - info.width_cap) > 1e-6
  const commitCap = () => { if (capChanged) onWidthCap(Math.round(capDraft * 100) / 100) }
  const fitRow = (
    <div className="ga-step-grid-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6, ...ring('fit') }}>
      {(info.fits?.length ? info.fits : []).map(fitBody)}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}
        title={t("How much wider than the shoe the foot may make it (1.00–1.10). Saved on release — nothing runs; the fit is then due: Re-fit or Run all applies it (local, no hub job).")}>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {t('Width cap')}
          <input type="range" min={CAP_MIN} max={CAP_MAX} step={0.01} value={capDraft}
            disabled={busy} style={{ width: 140 }}
            onChange={(e) => setCapDraft(Number(e.target.value))}
            onPointerUp={commitCap} onKeyUp={commitCap} onBlur={commitCap} />
          <span>×{capDraft.toFixed(2)}</span>
        </label>
        {info.width_cap < CAP_MAX - 1e-6 ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
            onClick={() => onWidthCap(null)}>{t('Default')}</button>
        ) : (
          <span className="ga-hint">
            {t("Default: a shoe without a shaft is widened to the foot up to ×1.65. Only a closed toe box is also raised, and only as a second try when the first fit is refused: up to ×1.5 high, after the hidden forefoot is slimmed. A lower cap keeps the item's look.")}
          </span>
        )}
      </div>
    </div>
  )

  const rows: Array<[string, ReactNode]> = [
    ['source', sourceRow], ['empty', emptyRow], ['cutout', cutoutRow], ['mesh', meshRow], ['insole', insoleRow],
    ['fit', fitRow],
  ]
  return (
    <div className="ga-step-grid" style={{ gridTemplateColumns: 'minmax(110px, 140px) minmax(0, 1fr)' }}>
      {rows.map(([step, row]) => (
        <Fragment key={step}>
          <StepLabel garment={info} step={step} label={FOOTWEAR_STEP_LABELS[step]} help={STEP_HELP[step]} />
          {row}
        </Fragment>
      ))}
    </div>
  )
}
