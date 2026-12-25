/**
 * GarmentStepGrid — the clothing chain of an own-mesh piece as one compact
 * grid (the Wardrobe's piece dialog, WardrobeGarment): one ROW per step
 * (worn → piece-only → cut-outs → mesh → fit), the views as COLUMNS. Each
 * image cell is a small thumbnail (a click enlarges it in the shared
 * lightbox) with its run badge, one status icon whose tooltip lists the gate
 * chips, a Regenerate icon button and the refused attempts as tiny thumbnails
 * (reason on hover). A missing image is a slim placeholder.
 *
 * The step names carry a tooltip with what the step makes and what a
 * Regenerate costs (hub jobs). Run clicks go through the caller (`onRun`,
 * useGarmentRun) and keep their immediate feedback (RunButton, runMark).
 *
 * Ruling A33: a view's button runs THAT view of its step alone. Its cost
 * stands beside it before the click (`viewRuns`, the server's per-view plan:
 * the view's hub jobs plus a follow-up — a new drafted front drafts its back
 * again). A view it needs that is not accepted disables it with the plain
 * reason, and a separate "Render … first" button names what it renders first
 * and the hub jobs of the whole click. A pair whose views disagree marks the
 * view to regenerate (a view button never repairs the pair).
 *
 * Ruling A37: every stored attempt tile has "Use this" (0 jobs; the hub jobs
 * of what becomes due after it — later images, mesh — from the server's
 * estimate on the button; fit and assembly on the CPU). A refused attempt
 * taken this way shows "Accepted by you" on the view until an image it was
 * made from changes ("Acceptance voided").
 * Ruling A46: each piece-only view has "Piece-only views from" — Auto, Generated (the image edit) or From the worn view (the
 * worn view minus the body, no hub job). The choice saves on its own and runs nothing; every option names what
 * it makes due (the view, its cut-out, the mesh, the fit — hub jobs, the fit on the CPU) before it is picked,
 * the cell's light says where the view comes from and why, and what is due now stands under the picker.
 * Ruling A46c: a piece-only cell's light describes the image IN USE for the view. Made from the worn view, it
 * shows that image's mask numbers (coverage, holes filled, skin removed, pair agreement) and never a number of a
 * generated image (the registration chips). Due from the other source, the cell has no image yet: its light is
 * information only and the accepted image it replaces is a small tile ("To be replaced"). A chip whose limit only
 * warns (the registration caps — the gate never refuses for them) lights yellow, not red, and "current" never
 * stands beside a red light.
 * Ruling A48a: the Mesh row shows the mesh in 3D — the accepted mesh as a small tile (a click opens the viewer
 * with Prepared / Raw, the base body as a ghost and the faces inside it in red, the share inside as a number),
 * each refused attempt of the last run as a tile of its own beside it (GarmentMeshView). Its Regenerate names
 * its hub job.
 * The hair row keeps its own layout (GarmentSteps).
 */
import { Fragment, useEffect, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useEnlarge } from '../../components/ZoomButton'
import { useI18n } from '../../i18n/I18nProvider'
import { clockSettings, formatDateTime, useClockSettings } from '../../lib/clockFormat'
import { RunBadge, RunButton } from './GarmentSteps'
import type { ImageStepSpec } from './GarmentSteps'
import {
  MESH_CHIPS, PIECE_VIEW_FROM, PIECE_VIEW_MADE, PIECE_VIEW_SOURCE, attemptTiles, chipResults, chipsForSource,
  fromWornLines, gateLight, metaBesideLight, num, openingChip, openingLines, pieceCellMode, pieceViewDueText,
  pieceViewReason, queueText, shownRecord, upscaleText, warningLines,
} from './garmentStyle'
import type { AttemptTile, ChipSpec, GarmentLimits, GarmentRunBody, LightState } from './garmentStyle'
import { SHELL_REBUILD_VIEWS, fitRowGate } from './garmentStyle'

/** A blocked button's visible reason (Ruling A140). */
const WARN_HINT: CSSProperties = { color: 'var(--warning, #d29922)' }
import { GarmentMeshTiles } from './GarmentMeshView'
import type { MeshAllowance } from './GarmentMeshView'
import { openingKey, viewKey } from './garmentDraft'
import type { GarmentEdit } from './garmentDraft'
import { MeshShapeControl } from './MeshShapeControl'
import { MeshJobFetch } from './MeshJobFetch'
import { MeshRegenerateDialog } from './MeshRegenerateDialog'
import { StepLight } from './StepRows'
import { armLightColour, armLightShort, armLightText } from './fitSettingsModel'
import { RefImage } from './RefImage'
import { GARMENT_VIEWS, runMark, runSlot } from './useGarment'
import type { FitBody, FitBodyFit } from './figureModel'
import type {
  AttemptUsePlan, AttemptUsePlans, CutoutOpeningChoice, CutoutOpeningInfo, GarmentImageStep, GarmentInfo,
  GarmentMeshJob, GarmentRunState, GarmentView, GateLimit, GhostTextChoice, GhostTextClass, GhostTextInfo, PieceViewChoice, PieceViewDue, PieceViewInfo, PieceViewOption, RunFeedback, ViewNeed, ViewRunPlan,
  ViewRunPlans,
} from './useGarment'

/** One mesher job per run; a refusal is offered, never meshed again on its own (`garment_mesh.MAX_ATTEMPTS`, A176). */
const MESH_ATTEMPTS = 1

/** Thumbnail height of an image cell (px). */
const THUMB_H = 112
const THUMB_W = 84

const FIT_STATUS: Record<string, string> = {
  accepted: 'Accepted',
  stale: 'Fitted on an older base model',
  outdated: 'Fitted from a replaced mesh',
  missing: 'Not fitted yet',
}
/** A177: a shell's fit is made from the piece-only views, not from a mesh. */
const SHELL_OUTDATED = 'Shell made from replaced piece-only views — rebuild it'
/** A selected body shape's fit in the fit row (Ruling A50b, `fit_attempts` entry status). */
const BODY_FIT_STATUS: Record<FitBody['status'], string> = {
  accepted: 'Accepted',
  user_accepted: 'Accepted by you',
  refused: 'Refused',
  stale: 'Out of date on this body',
  missing: 'Not fitted yet on this body',
}

const LIGHT_COLOR: Record<LightState, string> = {
  refused: 'var(--danger, #f85149)', warned: 'var(--warning, #d29922)', passed: 'var(--success, #3fb950)',
  info: 'var(--text-muted, #8b949e)',
}
const LIGHT_GLYPH: Record<LightState, string> = { refused: '✕', warned: '!', passed: '✓', info: 'i' }

const STATUS_ICON: CSSProperties = {
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  width: 18, height: 18, borderRadius: 9, fontSize: 11, fontWeight: 700, cursor: 'help', flex: 'none',
}

/** One status icon for a gate record (`gateLight`): ✓ every gated number
 *  passes, ✕ the gate refuses (a gated number fails, or the record names
 *  reasons), ! the gate passes but a number whose limit only warns is beyond
 *  it (Ruling A46c), i numbers only; the tooltip lists every chip with its
 *  limit, the warnings in plain words and the reasons. */
export function GateIcon({ specs, record, limits, view, extra }: {
  specs: ChipSpec[]
  record: Record<string, unknown> | null | undefined
  limits: Record<string, GateLimit> | undefined
  view?: string
  /** Lines put before the chips (state, metrics without a chip). */
  extra?: string[]
}) {
  const { t } = useI18n()
  if (!record && !extra?.length) return null
  const light = gateLight(specs, record, limits, view)
  const lines = [
    ...(extra || []),
    ...light.chips.map((c) => `${c.ok === false ? (c.warn ? '!' : '✕') : c.ok ? '✓' : '·'} ${t(c.label)} ${c.shown}${c.lim
      ? ` (${t('Limit')} ${c.lim})` : ` (${t('Reported, not gated')})`}`),
    ...warningLines(light, t).map((w) => `! ${w}`),
    ...light.reasons.map((r) => `✕ ${r}`),
  ]
  const color = LIGHT_COLOR[light.state]
  return (
    <span role="img" aria-label={lines.join('; ')} title={lines.join('\n')}
      style={{ ...STATUS_ICON, border: `1px solid ${color}`, color }}>
      {LIGHT_GLYPH[light.state]}
    </span>
  )
}

/** The steps after a "Use this", named as the grid names them (the estimate's step keys). */
const FOLLOW_STEP_WORDS: Record<string, string> = {
  worn: 'worn views', ghost: 'piece-only views', cutout: 'cut-outs', mesh: 'mesh', fit: 'fit',
}

/** "Use this" on one stored attempt (Ruling A37): 0 jobs for the click itself; the label names the hub jobs of
 *  what becomes due after it (the server's estimate), the tooltip what the click does — a refused attempt is
 *  accepted by the user ("Accepted by you"), voided when an image it was made from changes. */
function UseAttemptButton({ plan, label, attempt, disabled, onUse }: {
  plan: AttemptUsePlan
  label: string
  attempt: number
  disabled: boolean
  onUse: () => void
}) {
  const { t } = useI18n()
  if (plan.in_use) {
    return <span className="ga-hint" style={{ fontSize: '0.7em' }} title={t('This attempt is the image in use')}>{t('In use')}</span>
  }
  const follow = plan.follow_up
  const jobs = follow?.hub_jobs
  const cost = follow == null ? '' : jobs == null ? t('cost unknown')
    : jobs === 0 ? t('then no hub job') : jobs === 1 ? t('then 1 hub job') : t('then {n} hub jobs').replace('{n}', String(jobs))
  const steps = (follow?.steps || []).map((s) => t(FOLLOW_STEP_WORDS[s] || s)).join(', ')
  const title = [
    `${t('Use this')}: ${label} · ${t('Attempt')} ${attempt}`,
    plan.block ? t(plan.block) : '',
    !plan.block ? t('The click itself spends no hub job.') : '',
    !plan.block && plan.passing ? t('Its gate passed: it becomes the accepted image.') : '',
    !plan.block && !plan.passing
      ? t('Its gate refused it: you accept it ("Accepted by you"). Any change of an image it was made from voids that.')
      : '',
    follow ? `${t('Then due')}: ${steps || t('nothing')} — ${follow.note}` : '',
    follow ? t('The fit and the assembly run on the CPU.') : '',
  ].filter(Boolean).join('\n')
  return (
    <button type="button" className="ga-btn ga-btn-sm" style={{ fontSize: '0.68em', padding: '0 4px' }}
      disabled={disabled || !!plan.block} title={title} aria-label={title.split('\n')[0]}
      onClick={onUse}>
      {plan.block ? t('Use this') : `${t('Use this')}${cost ? ` · ${cost}` : ''}`}
    </button>
  )
}

/** The refused/replaced attempts of an image as tiny thumbnails (click =
 *  lightbox, reason and numbers on hover) — with "Use this" under each when
 *  the caller passes the plans (Ruling A37; the clothing grid); a tile with a
 *  `note` shows it instead (the image a piece-only view no longer uses, Ruling A46c). */
export function AttemptThumbs({ attempts, label, chips, limits, view, uses, busy = false, onUse }: {
  attempts: Array<Pick<AttemptTile, 'attempt' | 'gate' | 'url'> & Partial<AttemptTile>>
  label: string
  chips?: ChipSpec[]
  limits?: Record<string, GateLimit>
  view: string
  /** "Use this" per attempt number (`use_runs` of the panel); absent = no button. */
  uses?: Record<string, AttemptUsePlan>
  busy?: boolean
  onUse?: (attempt: number) => void
}) {
  const { t } = useI18n()
  const enlarge = useEnlarge()
  if (!attempts.length) return null
  return (
    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'flex-start' }}>
      {attempts.map((a) => {
        const alt = a.accepted ? `${label} · ${t('Accepted')}` : `${label} · ${t('Attempt')} ${a.attempt}`
        const zoom = enlarge({ src: a.url, alt })
        const refused = a.gate?.ok === false || !!a.gate?.reasons?.length
        const tip = [
          alt,
          a.note ? `${a.note}${a.noteTitle ? ` — ${a.noteTitle}` : ''}` : '',
          a.gate ? (refused ? t('Refused') : t('Passed')) : '',
          ...chipResults(chips || [], a.gate, limits, view)
            .filter((c) => c.ok === false).map((c) => `${c.warn ? '!' : '✕'} ${t(c.label)} ${c.shown} (${c.lim})`),
          ...(Array.isArray(a.gate?.reasons) ? (a.gate?.reasons as string[]) : []),
        ].filter(Boolean).join('\n')
        const plan = a.note ? undefined : uses?.[String(a.attempt)]
        return (
          <div key={a.key ?? a.attempt} style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 2 }}>
            <img src={a.url} alt={alt} {...zoom} title={tip}
              style={{
                ...zoom.style, width: 26, height: 34, objectFit: 'cover', borderRadius: 3,
                border: `1px solid ${refused ? 'var(--danger, #f85149)' : 'var(--success, #3fb950)'}`,
              }} />
            {a.note ? (
              <span className="ga-hint" style={{ fontSize: '0.7em' }} title={a.noteTitle}>{a.note}</span>
            ) : plan && onUse ? (
              <UseAttemptButton plan={plan} label={label} attempt={a.attempt} disabled={busy}
                onUse={() => onUse(a.attempt)} />
            ) : null}
          </div>
        )
      })}
    </div>
  )
}

/** The step name cell: name, tooltip (what it makes, what Regenerate costs),
 *  the step's own state (running / failed). */
export function StepLabel({ garment, step, label, help }: {
  garment: GarmentRunState | null
  step: string
  label: string
  help: string
}) {
  const { t } = useI18n()
  const failed = garment?.failed?.step === step && !garment.running_step ? garment.failed : null
  return (
    <div className="ga-step-grid-label" title={t(help)}>
      <span>{t(label)} <span aria-hidden className="ga-step-grid-help">?</span></span>
      {garment?.running_step === step ? <RunBadge mark="generating" /> : null}
      {failed ? (
        <span className="ga-run-badge" title={failed.error}
          style={{ borderColor: 'var(--danger, #f85149)', color: 'var(--danger, #f85149)' }}>
          {t('Failed')}
        </span>
      ) : null}
    </div>
  )
}

/** What each step makes and what its Regenerate costs (tooltips). */
const STEP_HELP: Record<string, string> = {
  worn: 'Worn views: the base body wearing this piece — the front an image edit of the base front, the back a draft composited onto the base back on the CPU (no second render; when nothing of the piece shows from behind, the back stays the base back). Regenerate: one hub image job for that view (a second attempt when the gate refuses it) — that view only; a new front drafts the back again from it in the same run. The later images and the mesh are dropped, Run all or the Build makes them again.',
  ghost: 'Piece-only views: the piece alone, the body removed, aligned to the worn view. The front takes its length from the accepted back, so the back comes first. Each view comes from the image edit (Generated) or from the worn view minus the base body (no hub job) — “Piece-only views from” under the view; Auto keeps the edit for a loose piece and takes the worn view when the edit is refused or adds a part the worn piece does not have. Regenerate: one hub image job for a generated view (a second attempt when the gate refuses it), none from the worn view — that view only; the later images of the view and the mesh are dropped, Run all or the Build makes them again.',
  cutout: 'Cut-outs: the piece-only views squared and upscaled as the mesh input, transparent where the worn view shows the body through an opening of the piece. Regenerate: local crop plus a routed upscale job (none when the piece-only view is unchanged: its colours are reused) — this step only; a changed cut-out drops the mesh, Run all or the Build makes it and the fit again.',
  mesh: 'Mesh: a 3D mesh built from both cut-outs and decimated. Regenerate: one hub mesh job (a second attempt when the gate refuses it) — this step only; the fit then reads outdated and stays in use until Re-fit, Run all or the Build fits it again.',
  fit: 'Fit: the mesh fitted onto the rigged body it is worn on (the plain body, or a body shape). Re-fit runs locally — no hub job.',
}

/** Why a view needs another one, said on its disabled button (Ruling A33). */
const NEED_TEXT: Record<ViewNeed, string> = {
  source: 'This image is made from that one.',
  draft: 'The back is drafted from the front.',
  pair: 'The front takes its length from the back.',
}

/** Ruling A46b: an accepted image gated under an older gate version, being re-gated in the background. */
const CHECKING_TEXT = 'Checking against the current gate…'

function dueJobs(due: PieceViewDue[]): number {
  return due.reduce((n, d) => n + d.jobs, 0)
}

/** "Piece-only views from" of one piece-only view (Ruling A46): the picker (each option with what it makes due), the plain
 *  reason under it and what is due — now, or once the edit is saved. */
function PieceViewSourcePicker({ info, value, label, disabled, onSet }: {
  info: PieceViewInfo
  /** The choice as edited (the dialog's draft). */
  value: PieceViewChoice
  label: string
  disabled: boolean
  onSet: (choice: PieceViewChoice) => void
}) {
  const { t } = useI18n()
  const options = info.options
  if (!options) return null
  // Ruling A46b: while the accepted image is re-gated under the current gate version, Auto names no source yet.
  const checking = !!info.checking
  const text = (choice: PieceViewChoice) => {
    const o = options[choice]
    const name = choice === 'auto'
      ? `${t('Auto')} (→ ${checking ? t('Checking…') : t(PIECE_VIEW_SOURCE[o.source])})`
      : t(PIECE_VIEW_SOURCE[choice])
    if (choice === info.choice || !o.due.length) return name
    return `${name} · ${t('then {n}').replace('{n}', upToText(dueJobs(o.due), t))} + ${t('fit')}`
  }
  const reason = info.why ? pieceViewReason(info as PieceViewOption, t) : ''
  const due = (value === info.choice ? info.due : options[value].due) || []
  const title = [
    `${t('Piece-only views from')} · ${label}`,
    checking ? t(CHECKING_TEXT) : reason,
    ...(['auto', 'generated', 'worn'] as PieceViewChoice[]).map((c) => {
      const o = options[c]
      return `${text(c)}${o.due.length ? ` — ${t('makes due')}: ${pieceViewDueText(o.due, t)}` : ` — ${t('nothing becomes due')}`}`
    }),
    t('Saving runs nothing: Run all or the Build makes what is due.'),
  ].filter(Boolean).join('\n')
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
      <label style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap', fontSize: '0.75em' }}
        title={title}>
        <span>{t('Piece-only views from')}</span>
        <select className="ga-input" style={{ fontSize: '0.95em', padding: '0 2px', maxWidth: '100%' }}
          value={value} disabled={disabled} aria-label={`${t('Piece-only views from')} · ${label}`}
          onChange={(e) => onSet(e.target.value as PieceViewChoice)}>
          {(['auto', 'generated', 'worn'] as PieceViewChoice[]).map((c) => (
            <option key={c} value={c}>{text(c)}</option>
          ))}
        </select>
      </label>
      {checking ? (
        <div className="ga-hint" style={{ fontSize: '0.7em' }}>{t(CHECKING_TEXT)}</div>
      ) : due.length ? (
        <div className="ga-hint" style={{ fontSize: '0.7em', color: 'var(--warning, #d29922)' }} title={reason}>
          {value === info.choice ? t('Now due') : t('Due once saved')}: {pieceViewDueText(due, t)}
        </div>
      ) : null}
    </div>
  )
}

const GHOST_TEXT_NAME: Record<GhostTextClass, string> = {
  collar: 'Collar, sleeves and hem',
  waistband: 'Waistband and leg openings',
  plain: 'Person removed only',
}

/** A183, "Piece-only text": which text the piece's piece-only renders say — Auto (by the slots), the collar text, the
 *  waistband text or the person removed only (a bra, gloves, a belt). It makes nothing due. */
function GhostTextPicker({ info, value, disabled, onSet }: {
  info: GhostTextInfo
  /** The choice as edited (the dialog's draft). */
  value: GhostTextChoice
  disabled: boolean
  onSet: (choice: GhostTextChoice) => void
}) {
  const { t } = useI18n()
  const choices: GhostTextChoice[] = ['auto', 'collar', 'waistband', 'plain']
  const name = (c: GhostTextChoice) => c === 'auto' ? `${t('Auto')} (→ ${t(GHOST_TEXT_NAME[info.auto])})` : t(GHOST_TEXT_NAME[c])
  const title = [
    t('Piece-only text'),
    t('What the piece-only render asks for. Collar, sleeves and hem: tops, dresses, jackets. Waistband and leg openings: trousers, skirts, briefs. Person removed only: a bra, gloves, warmers, a belt — nothing inside to reconstruct.'),
    `${t('Now')}: ${info.texts[info.effective].back}`,
    t('Saving runs nothing and makes nothing due: the next piece-only render says it.'),
  ].join('\n')
  return (
    <label style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap', fontSize: '0.75em' }} title={title}>
      <span>{t('Piece-only text')}</span>
      <select className="ga-input" style={{ fontSize: '0.95em', padding: '0 2px', maxWidth: '100%' }}
        value={value} disabled={disabled} aria-label={t('Piece-only text')}
        onChange={(e) => onSet(e.target.value as GhostTextChoice)}>
        {choices.map((c) => <option key={c} value={c}>{name(c)}</option>)}
      </select>
    </label>
  )
}

/** A183, "Upload piece-only view…": a file picker behind a button; the image becomes the view (gated, a refused one
 *  accepted by you), no hub job. */
function UploadViewButton({ label, disabled, onUpload }: {
  label: string
  disabled: boolean
  onUpload: (file: File) => void
}) {
  const { t } = useI18n()
  return (
    <label className="ga-btn ga-btn-sm" style={{ fontSize: '0.75em', cursor: disabled ? 'default' : 'pointer',
      opacity: disabled ? 0.5 : 1, alignSelf: 'flex-start' }}
      title={[`${t('Upload piece-only view…')} · ${label}`,
        t('An image made outside (same framing as the base view: the worn view as input). It is registered and gated like a render and becomes this view — refused by its gate, it is accepted by you. No hub job; the mesh and the fit become due. Undo takes it back.'),
      ].join('\n')}>
      {t('Upload piece-only view…')}
      <input type="file" accept="image/png,image/jpeg,image/webp" disabled={disabled} style={{ display: 'none' }}
        aria-label={`${t('Upload piece-only view…')} · ${label}`}
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (file) onUpload(file)
        }} />
    </label>
  )
}

const OPENING_CHOICE: Record<CutoutOpeningChoice, string> = { auto: 'Auto', off: 'Off' }

/** "Openings from the worn view" of one cut-out view (Ruling A60): the picker (each option with what it makes due)
 *  and what is due — now, or once the edit is saved. */
function CutoutOpeningsPicker({ info, value, label, disabled, onSet }: {
  info: CutoutOpeningInfo
  /** The choice as edited (the dialog's draft). */
  value: CutoutOpeningChoice
  label: string
  disabled: boolean
  onSet: (choice: CutoutOpeningChoice) => void
}) {
  const { t } = useI18n()
  const options = info.options
  if (!options) return null
  const text = (choice: CutoutOpeningChoice) => {
    const o = options[choice]
    const name = t(OPENING_CHOICE[choice])
    if (choice === info.choice || !o.due.length) return name
    return `${name} · ${t('then {n}').replace('{n}', upToText(dueJobs(o.due), t))} + ${t('fit')}`
  }
  const due = (value === info.choice ? info.due : options[value].due) || []
  const title = [
    `${t('Openings from the worn view')} · ${label}`,
    t('Auto: the cut-out is transparent where the worn view shows the body through an enclosed opening of the piece (a neckline, an open front), so the mesh gets a real hole. Off: the cut-out stays as the piece-only view shows it.'),
    ...(['auto', 'off'] as CutoutOpeningChoice[]).map((c) => {
      const o = options[c]
      return `${text(c)}${o.due.length ? ` — ${t('makes due')}: ${pieceViewDueText(o.due, t)}` : ` — ${t('nothing becomes due')}`}`
    }),
    t('Saving runs nothing: Run all or the Build makes what is due.'),
  ].join('\n')
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
      <label style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap', fontSize: '0.75em' }}
        title={title}>
        <span>{t('Openings from the worn view')}</span>
        <select className="ga-input" style={{ fontSize: '0.95em', padding: '0 2px', maxWidth: '100%' }}
          value={value} disabled={disabled} aria-label={`${t('Openings from the worn view')} · ${label}`}
          onChange={(e) => onSet(e.target.value as CutoutOpeningChoice)}>
          {(['auto', 'off'] as CutoutOpeningChoice[]).map((c) => (
            <option key={c} value={c}>{text(c)}</option>
          ))}
        </select>
      </label>
      {due.length ? (
        <div className="ga-hint" style={{ fontSize: '0.7em', color: 'var(--warning, #d29922)' }}>
          {value === info.choice ? t('Now due') : t('Due once saved')}: {pieceViewDueText(due, t)}
        </div>
      ) : null}
    </div>
  )
}

/** "1 hub job" / "3 hub jobs" / "no hub job". */
function jobsText(n: number, t: (s: string) => string): string {
  return n === 0 ? t('no hub job') : n === 1 ? t('1 hub job') : t('{n} hub jobs').replace('{n}', String(n))
}

/** A190: the retry line of a view's cost — a piece-only view spends at most `max_jobs` per run, then it is offered. */
function attemptsText(plan: ViewRunPlan | undefined, t: (s: string) => string): string {
  return plan?.max_jobs
    ? t('At most {n} hub jobs for this piece-only view per run — after that it is offered: Use this, Upload or Regenerate.')
      .replace('{n}', String(plan.max_jobs))
    : t('First attempts — a refused attempt is tried once more.')
}

/** "up to 1 hub job" / "up to 3 hub jobs" / "no hub job" (first attempts; a refused attempt retries). */
/** Ruling A58: the running mesh job of the Mesh row — since when (and how long), which hub job of up to how many,
 *  and, when another mesh was chosen during it, that its result will stay a kept mesh. Ticks every second. */
function MeshJobLine({ job }: { job: GarmentMeshJob }) {
  const { t } = useI18n()
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const started = Date.parse(job.started_at)
  const seconds = Number.isFinite(started) ? Math.max(0, Math.round((now - started) / 1000)) : null
  const elapsed = seconds == null ? '' : seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`
  const hub = t('hub job {n} of up to {max}').replace('{n}', String(Math.max(1, job.hub_jobs)))
    .replace('{max}', String(job.max_hub_jobs))
  const title = [
    t('A mesh job of this piece runs. Choosing a kept mesh and Re-fit work meanwhile (CPU, 0 hub jobs).'),
    job.chosen ? t('Another mesh was chosen during the job: its result will stay a kept mesh, not applied.')
      : t('Its result becomes the mesh of the piece unless you choose another mesh first.'),
  ].join('\n')
  return (
    <span className="ga-run-badge ga-run-badge-live" title={title}
      style={{ borderColor: 'var(--accent, #6aa9ff)', color: 'var(--accent, #6aa9ff)', whiteSpace: 'nowrap' }}>
      {`${t('Mesh job running')} · ${t('since {time}').replace('{time}', formatDateTime(job.started_at, clockSettings()))}`}
      {elapsed ? ` (${elapsed})` : ''}{` · ${hub}`}
      {job.chosen ? ` · ${t('another mesh chosen')}` : ''}
    </span>
  )
}

function upToText(n: number, t: (s: string) => string): string {
  return n === 0 ? t('no hub job') : n === 1 ? t('up to 1 hub job') : t('up to {n} hub jobs').replace('{n}', String(n))
}

export function GarmentStepGrid({ garment, imageSteps, stepLabels, limits, fitChips, busy, onRun, feedback,
  viewRuns = null, useRuns = null, onUse, edit, onUploadView, meshFetchUrl = null, meshBackendsUrl = null, onMeshFetched, pieceName = '',
  meshAllowance = null, refitOn = '', refitBlock = '', shownFit = null, onMeshUse, imageUseBusy, onMeshDelete,
  onMeshDeleteAll, meshDeleteBlock = '' }: {
  garment: GarmentInfo | null
  imageSteps: ImageStepSpec[]
  stepLabels: Record<string, string>
  limits: GarmentLimits
  fitChips: ChipSpec[]
  busy: boolean
  onRun: (body: GarmentRunBody, slot?: string) => void
  feedback?: RunFeedback
  /** Each view button's cost and prerequisites (the panel's `view_runs`, Ruling A33); null = unknown. */
  viewRuns?: ViewRunPlans | null
  /** "Use this" on each stored attempt (the panel's `use_runs`, Ruling A37); null = no button. */
  useRuns?: AttemptUsePlans | null
  /** "Use this" clicked on `attempt` of `view` of `step` (0 jobs; the caller posts it and reloads). */
  onUse?: (step: string, view: GarmentView, attempt: number) => void
  /** The dialog's draft (garmentDraft.ts), for "Piece-only views from" (Ruling A46), "Piece-only text" (A183) and
   *  "Openings from the worn view" (Ruling A60). Absent = no pickers. */
  edit?: GarmentEdit
  /** A183: "Upload piece-only view…" of a view (the caller posts the file and reloads). Absent = no button. */
  onUploadView?: (view: GarmentView, file: File) => void
  /** "Fetch finished job…" on the mesh row (MeshJobFetch): its POST url, null hides it. */
  meshFetchUrl?: string | null
  /** A187: the mesh Regenerate dialog's backend choices (`GET …/mesh-backends`). */
  meshBackendsUrl?: string | null
  /** The mesh record changed through a fetched job: reload the panel. */
  onMeshFetched?: () => void
  /** The piece's name (the mesh viewer's title). */
  pieceName?: string
  /** Ruling A48c: the plain body's fit allowance, edited and previewed beside the mesh viewer; null = none. */
  meshAllowance?: MeshAllowance | null
  /** Ruling A50: the body shape selected in the dialog's body switch ("" = the plain body) — Re-fit fits on it and
   *  says so. */
  refitOn?: string
  /** Ruling A67: why Re-fit cannot run on the selected body ("" when it can) — the button is disabled with it. */
  refitBlock?: string
  /** Ruling A50b: the selected body shape's fit — the fit row then shows THAT fit (status, widening, triangles,
   *  build time, chips, arm light), named with the body; null fit = "Not fitted yet on this body". Absent: the
   *  plain body's fit (the garment's own fit step). */
  shownFit?: { name: string; status: FitBody['status']; fit: FitBodyFit | null } | null
  /** Ruling A58: "Use this" on kept mesh `slot` (0 hub jobs, then the fit on the CPU) — usable while a mesh job
   *  runs; the caller posts it and reloads. Absent = no button. */
  onMeshUse?: (slot: number) => void
  /** Ruling A128: delete one Mesh-row tile (slot 0 = the mesh in use) / every mesh of the piece; the caller confirms. */
  onMeshDelete?: (slot: number, label: string) => void
  onMeshDeleteAll?: () => void
  /** Ruling A131: why the Mesh row's Delete buttons wait (a run of the piece or the character's Build); "" = they can. */
  meshDeleteBlock?: string
  /** "Use this" on an image attempt: busy also while a run of the piece holds its run lock (a new image would drop
   *  the mesh a running mesh job makes). Defaults to `busy`. */
  imageUseBusy?: boolean
}) {
  useClockSettings()
  const { t } = useI18n()
  const [pickMesh, setPickMesh] = useState(false)
  const viewLabel = (view: GarmentView) => (view === 'front' ? t('Front view') : view === 'back' ? t('Back view')
    // A190: side views exist only for shell pieces, and their worn / piece-only views show the arms raised
    : view === 'left' ? t('Left view · arms up') : t('Right view · arms up'))
  /** "Piece-only · Back view" — a view of a step, as the cells name it. */
  const viewName = (step: string, view: GarmentView) => `${t(stepLabels[step] || step)} · ${viewLabel(view)}`
  const steps = garment?.steps ?? {}
  // A185: a shell piece with "Side views for the shell" has left / right worn and piece-only views too
  const views: readonly GarmentView[] = garment?.views?.length ? garment.views : GARMENT_VIEWS
  // A view left out after an empty drafted back counts as done.
  const accepted = (step: GarmentImageStep, view: GarmentView) =>
    !!steps[step]?.[view]?.accepted || !!steps[step]?.[view]?.skipped
  const lastImage = imageSteps[imageSteps.length - 1]?.step
  const order = [...imageSteps.map((s) => s.step), 'mesh', 'fit']
  const mesh = steps.mesh
  const fit = steps.fit
  const cutoutsReady = !!lastImage && GARMENT_VIEWS.every((v) => accepted(lastImage, v))
  // Ruling A48d: a shell piece skips the cut-outs and the hub mesh job (its chain is worn → ghost → fit).
  const shellPiece = meshAllowance?.info.mesh_shape?.resolved === 'shell'
  // Ruling A140: a shell piece's fit runs once its piece-only views (the last image step it keeps) are accepted.
  const shellViewsStep = imageSteps.map((x) => x.step).filter((x) => x !== 'cutout').pop()
  // A177: piece-only views due for a shell piece (another source chosen): the shell's rebuild makes them first.
  // A185: side views turned on but not made yet count as due too — their worn and piece-only views, by the plans
  const sideSteps = imageSteps.map((x) => x.step).filter((x) => x !== 'cutout')
  const sidesMissing = shellPiece && !!steps.fit && steps.fit.status !== 'missing' ? views.filter((v) => !GARMENT_VIEWS.includes(v as typeof GARMENT_VIEWS[number]))
    .flatMap((v) => sideSteps.filter((st) => !accepted(st, v)).map((st) => ({ step: st, view: v }))) : []
  const viewsDueJobs = (shellPiece ? GARMENT_VIEWS.reduce((n, v) => n + (garment?.piece_views?.[v]?.due ?? [])
    .filter((d) => d.step === 'ghost').reduce((m, d) => m + (d.jobs || 0), 0), 0) : 0)
    + sidesMissing.reduce((n, m) => n + (viewRuns?.[m.step]?.[m.view]?.jobs ?? 1), 0)
  const viewsDue = shellPiece && (sidesMissing.length > 0 || GARMENT_VIEWS.some((v) => (garment?.piece_views?.[v]?.due ?? [])
    .some((d) => d.step === 'ghost')))
  const fitGate = fitRowGate({
    shell: shellPiece, meshAccepted: mesh?.status === 'accepted',
    viewsReady: !!shellViewsStep && views.every((v) => accepted(shellViewsStep, v)),
    fitMade: !!fit && fit.status !== 'missing', refitBlock: refitBlock || '', buildRunning: !!garment?.build_fits_piece,
    viewsDue: viewsDue && !refitOn,
  })
  const columns = `minmax(110px, 140px) repeat(${views.length}, minmax(0, 1fr))`

  const imageCell = (spec: ImageStepSpec, index: number, view: GarmentView): ReactNode => {
    const { step, chips } = spec
    const img = steps[step]?.[view]
    const prev = index > 0 ? imageSteps[index - 1].step : undefined
    const plan: ViewRunPlan | undefined = viewRuns?.[step]?.[view]
    const missing = plan?.missing ?? []
    // Ruling A33: the server's plan names every view this one needs; without a plan the grid's own rule stands.
    const needs = missing.length
      ? t('Needs {what} first').replace('{what}', missing.length === 1 ? viewName(missing[0].step, missing[0].view)
        : t('{n} views').replace('{n}', String(missing.length)))
      : undefined
    const blocked = img?.skipped ? t('Not made: nothing of the piece shows from behind')
      : needs ?? (!plan && prev && !accepted(prev, view) ? t('Run the previous step first') : undefined)
    const label = viewName(step, view)
    const cost = plan && !img?.skipped
      ? `${jobsText(plan.jobs, t)}${plan.follow_up_jobs ? ` + ${t('{n} follow-up').replace('{n}', String(plan.follow_up_jobs))}` : ''}`
      : ''
    const costTitle = plan ? [
      `${t('This view')}: ${jobsText(plan.jobs, t)}`,
      ...plan.follow_up.map((f) => `${t('Then')} ${viewName(f.step, f.view)}: ${jobsText(f.jobs, t)} — ${t(NEED_TEXT[f.why])}`),
      attemptsText(plan, t),
    ].join('\n') : ''
    const needsTitle = missing.length ? [
      ...missing.map((m) => `${viewName(m.step, m.view)} — ${t(NEED_TEXT[m.why])}`),
    ].join('\n') : ''
    const firstTotal = plan ? plan.prerequisite_jobs + plan.jobs + plan.follow_up_jobs : 0
    const firstSlot = `${runSlot({ step, view })}|first`
    const pairRedo = garment?.pair && !garment.pair.agree && garment.pair.step === step && garment.pair.redo === view
    const mark = runMark(feedback, garment, order, step, view)
    const slot = runSlot({ step, view })
    const ring = mark === 'redo' ? 'var(--warning, #d29922)' : mark || feedback?.pending === slot
      ? 'var(--accent, #6aa9ff)' : null
    // Ruling A46: where a piece-only view comes from, and why — in the cell's light.
    const pieceView = step === 'ghost' && !img?.skipped ? garment?.piece_views?.[view] : undefined
    // Ruling A46b: re-gated under the current gate version now — the stored verdict's source and reason wait.
    const checking = !!garment?.regate_checking?.some((c) => c.step === step && c.view === view)
    // Ruling A46c: the light describes the image IN USE. Due from the other source, no image drives the cell yet
    // (`pending`): the accepted one it replaces is a small tile.
    const pending = step === 'ghost' && pieceCellMode(img, pieceView, checking) === 'pending'
    const dueFrom = pending && pieceView?.source
      ? t('Due: made again from {source}').replace('{source}', t(PIECE_VIEW_FROM[pieceView.source])) : ''
    const usedSource = step === 'ghost' && !pending ? pieceView?.made_from : undefined
    // Ruling A60: the cut-out's opening from the worn view (its chip, the light's lines, the picker).
    const openingInfo = step === 'cutout' && !img?.skipped ? garment?.cutout_openings?.[view] : undefined
    const chip = step === 'cutout' && img?.url ? openingChip(img.opening, t) : null
    const cellChips = chipsForSource(chips || [], chips ? limits[step] : undefined, usedSource)
    const cellRecord = pending ? null : shownRecord(img)
    const light = gateLight(cellChips, cellRecord, chips ? limits[step] : undefined, view)
    const sourceLines = pieceView?.why ? [
      !pending && pieceView.made_from ? t(PIECE_VIEW_MADE[pieceView.made_from]) : '',
      !checking && pieceView.made_from && pieceView.source && pieceView.source !== pieceView.made_from
        ? t('Due: made again from {source}').replace('{source}', t(PIECE_VIEW_FROM[pieceView.source])) : '',
      checking ? '' : pieceViewReason(pieceView as PieceViewOption, t),
      pending ? t('The image it replaces is shown as a small tile; it is not used.') : '',
      ...(usedSource === 'worn' ? fromWornLines(img?.from_worn, garment?.pair, t) : []),
    ].filter(Boolean) : []
    const stateLines = [
      label,
      pending ? '' : img?.url ? (img.accepted ? t('Accepted') : t('Not accepted')) : img?.skipped ? t('Not made: nothing of the piece shows from behind') : t('No render yet'),
      checking ? t(CHECKING_TEXT) : '',
      ...sourceLines,
      img?.empty ? t('Nothing of the piece shows from behind — the base back unchanged') : '',
      !pending && img?.created_at ? formatDateTime(img.created_at, clockSettings()) : '',
      step === 'cutout' && img?.url
        ? [img.side ? `${t('Square side')} ${img.side} px` : '', upscaleText(img.upscale, t)].filter(Boolean).join(' · ')
        : '',
      ...openingLines(openingInfo, t),
    ].filter(Boolean)
    const tiles = attemptTiles(img, useRuns?.[step]?.[view], pending && pieceView?.source ? {
      note: t('To be replaced'),
      title: t('Not used: the view is made again from {source}').replace('{source}', t(PIECE_VIEW_FROM[pieceView.source])),
    } : undefined)
    return (
      <div key={view} className="ga-step-grid-cell"
        style={ring ? { outline: `2px solid ${ring}`, outlineOffset: -1 } : undefined}>
        {img?.url && !pending ? (
          <RefImage key={img.url} src={img.url} width={THUMB_W} height={THUMB_H} label={label}
            meta={metaBesideLight(img, light.state)} compact checker={step === 'cutout'} />
        ) : pending ? (
          <div className="ga-step-grid-empty" title={dueFrom}>{dueFrom}</div>
        ) : (
          <div className="ga-step-grid-empty" title={img?.skipped ? t('Not made: nothing of the piece shows from behind') : t('No render yet')}>
            {img?.skipped ? t('Not made: nothing of the piece shows from behind') : t('No render yet')}
          </div>
        )}
        <div className="ga-step-grid-side">
          <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
            {img?.url || img?.attempts?.length ? (
              <GateIcon specs={cellChips} record={cellRecord} limits={chips ? limits[step] : undefined}
                view={view} extra={stateLines} />
            ) : null}
            {pending ? null : img?.url && img.user_accepted?.holds ? (
              <span className="ga-run-badge"
                title={[t('Its gate refused it; you chose it with “Use this”.'), ...img.user_accepted.reasons].join('\n')}
                style={{ borderColor: 'var(--success, #3fb950)', color: 'var(--success, #3fb950)' }}>
                {t('Accepted by you')}
              </span>
            ) : img?.url && !img.accepted ? (
              <span className="ga-run-badge"
                title={img.user_accepted ? t('Your acceptance no longer holds: an image it was made from changed') : undefined}
                style={{ borderColor: 'var(--danger, #f85149)', color: 'var(--danger, #f85149)' }}>
                {img.user_accepted ? t('Acceptance voided') : t('Refused')}
              </span>
            ) : null}
            <RunBadge mark={mark}
              title={mark === 'queued' ? queueText(garment, feedback, stepLabels, t) : undefined} />
            {openingInfo?.due?.length ? (
              <span className="ga-run-badge" title={openingLines(openingInfo, t).join('\n')}
                style={{ borderColor: 'var(--warning, #d29922)', color: 'var(--warning, #d29922)' }}>
                {t('Due')}
              </span>
            ) : null}
            {chip ? (
              <span className="ga-run-badge" title={chip.title}
                style={chip.cut ? { borderColor: 'var(--accent, #6aa9ff)', color: 'var(--accent, #6aa9ff)' } : undefined}>
                {chip.label}
              </span>
            ) : null}
            {pairRedo ? (
              <span className="ga-run-badge"
                title={[garment?.pair?.error || '', t('Regenerate this view — or Run all renders it again.')]
                  .filter(Boolean).join('\n')}
                style={{ borderColor: 'var(--warning, #d29922)', color: 'var(--warning, #d29922)' }}>
                {t('Does not match the other view')}
              </span>
            ) : null}
          </div>
          <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
            <RunButton
              feedback={feedback}
              slot={slot}
              disabled={busy || !garment || !!blocked}
              title={blocked ? [blocked, needsTitle].filter(Boolean).join('\n')
                : [`${img?.url ? t('Regenerate') : t('Generate')}: ${label}`, costTitle, t(STEP_HELP[step] || '')]
                  .filter(Boolean).join('\n')}
              ariaLabel={`${img?.url ? t('Regenerate') : t('Generate')} · ${label}${cost ? ` · ${cost}` : ''}`}
              label={img?.url ? '↻' : t('Generate')}
              startingLabel="…"
              onClick={() => onRun({ step, view, force: true })}
            />
            {cost ? <span className="ga-hint" title={costTitle}>{cost}</span> : null}
          </div>
          {pieceView?.options && edit ? (
            <PieceViewSourcePicker info={pieceView} value={edit.draft[viewKey(view)] ?? pieceView.choice} label={label}
              disabled={edit.saving} onSet={(choice) => edit.set({ [viewKey(view)]: choice })} />
          ) : null}
          {step === 'ghost' && !img?.skipped && onUploadView ? (
            <UploadViewButton label={label} disabled={busy || !garment || !!imageUseBusy}
              onUpload={(file) => onUploadView(view, file)} />
          ) : null}
          {step === 'ghost' && view === 'front' && garment?.ghost_text && edit ? (
            <GhostTextPicker info={garment.ghost_text} value={edit.draft.ghost_text ?? garment.ghost_text.choice}
              disabled={edit.saving} onSet={(ghost_text) => edit.set({ ghost_text })} />
          ) : null}
          {openingInfo?.options && edit ? (
            <CutoutOpeningsPicker info={openingInfo} value={edit.draft[openingKey(view)] ?? openingInfo.choice} label={label}
              disabled={edit.saving} onSet={(choice) => edit.set({ [openingKey(view)]: choice })} />
          ) : null}
          {needs ? (
            <>
              <div className="ga-hint" title={needsTitle}>{needs}</div>
              <RunButton
                feedback={feedback}
                slot={firstSlot}
                disabled={busy || !garment}
                title={[
                  ...missing.map((m) => `${viewName(m.step, m.view)}: ${jobsText(m.jobs, t)} — ${t(NEED_TEXT[m.why])}`),
                  `${t('Then')} ${label}: ${jobsText(plan?.jobs ?? 0, t)}`,
                  ...(plan?.follow_up ?? []).map((f) => `${t('Then')} ${viewName(f.step, f.view)}: ${jobsText(f.jobs, t)}`),
                  attemptsText(plan, t),
                ].join('\n')}
                label={`${t('Render {what} first').replace('{what}', missing.length === 1
                  ? viewName(missing[0].step, missing[0].view) : t('{n} views').replace('{n}', String(missing.length)))}`
                  + ` — ${upToText(firstTotal, t)}`}
                onClick={() => onRun({ step, view, force: true, prerequisites: true }, firstSlot)}
              />
            </>
          ) : null}
          <AttemptThumbs attempts={tiles} label={label} chips={chips}
            limits={chips ? limits[step] : undefined} view={view} uses={useRuns?.[step]?.[view]}
            busy={(imageUseBusy ?? busy) || !garment}
            onUse={onUse ? (n) => onUse(step, view, n) : undefined} />
        </div>
      </div>
    )
  }

  // The counts of the stored files when the view names them (the tiles and the viewer show those), else the
  // decimator's record (it counts before the export drops degenerate triangles).
  const trisRaw = mesh?.view?.raw?.tris ?? mesh?.metrics.tris_raw
  const trisPrepared = mesh?.view?.prepared?.tris ?? mesh?.metrics.tris_prepared
  // Ruling A58: the piece's mesh job in flight — its time and hub-job count; the tiles and Re-fit stay usable.
  const meshJob = mesh?.job ?? null
  const meshText = [
    // A171: a shell piece's stored generated mesh is not used — the line says so instead of "Accepted".
    shellPiece ? (!mesh || mesh.status === 'missing' ? t('Shell from the body') : t('Generated mesh · not used')) : !mesh || mesh.status === 'missing' ? t('Not built yet') : mesh.status === 'refused' ? t('Refused')
      : mesh.user_accepted ? t('Accepted by you') : t('Accepted'),
    trisRaw != null && trisPrepared != null
      ? `${t('Triangles')} ${trisRaw.toLocaleString()} → ${trisPrepared.toLocaleString()}`
      : '',
    mesh?.metrics.backend || '',
    mesh?.created_at ? formatDateTime(mesh.created_at, clockSettings()) : '',
  ].filter(Boolean).join(' · ')
  const meshAttempts = mesh?.status === 'refused'
    ? mesh.gates.map((g, i) => `${t('Attempt')} ${num(g.attempt) ?? i + 1}: ${(g.reasons || []).join('; ') || '–'}`)
    : []
  const plainRecord = fit && fit.status !== 'missing'
    ? fit.metrics
    : garment?.failed?.step === 'fit' && garment.failed.gates?.metrics
      ? (garment.failed.gates.metrics as Record<string, unknown>)
      : null
  // Ruling A50b: under a selected body shape every number of this row is that body's fit.
  const fitRecord = shownFit
    ? (shownFit.fit ? { ...shownFit.fit.metrics, reasons: shownFit.fit.reasons } : null) : plainRecord
  const armInfo = shownFit ? shownFit.fit?.fit_settings ?? null : garment?.fit_settings ?? null
  const fitTris = shownFit ? shownFit.fit?.tris : fit?.tris
  const fitBuilt = shownFit ? shownFit.fit?.created_at : fit?.created_at
  // garment_fit.scale_retry: the factor a too-small piece was widened by (1.0 = not widened), the largest tried.
  const widened = num(fitRecord?.scale_retry)
  const triedUpTo = num(fitRecord?.scale_retry_max)
  const widenText = widened != null && widened > 1
    ? t('Widened {pct} % to fit').replace('{pct}', String(Math.round((widened - 1) * 100)))
    : triedUpTo != null && triedUpTo > 1
      ? t('Widened up to {pct} %, still too small').replace('{pct}', String(Math.round((triedUpTo - 1) * 100)))
      : ''
  const fitText = [
    shownFit ? `${shownFit.name}: ${t(shownFit.fit ? BODY_FIT_STATUS[shownFit.status] : BODY_FIT_STATUS.missing)}`
      : t(shellPiece && fit?.status === 'outdated' ? SHELL_OUTDATED : FIT_STATUS[fit?.status || 'missing']),
    widenText,
    fitTris ? `${t('Triangles')} ${fitTris.toLocaleString()}` : '',
    fitBuilt ? formatDateTime(fitBuilt, clockSettings()) : '',
  ].filter(Boolean).join(' · ')

  return (
    <div className="ga-step-grid" style={{ gridTemplateColumns: columns }}>
      <div />
      {views.map((v) => <div key={v} className="ga-step-grid-head">{viewLabel(v)}</div>)}

      {imageSteps.map((spec, index) => (
        <Fragment key={spec.step}>
          <StepLabel garment={garment} step={spec.step} label={stepLabels[spec.step] || spec.step}
            help={STEP_HELP[spec.step] || ''} />
          {shellPiece && spec.step === 'cutout' ? (
            <div className="ga-step-grid-row" style={{ gridColumn: `span ${views.length}` }}>
              <span className="ga-hint">{t('Not needed: the shell is made from the piece-only views')}</span>
            </div>
          ) : views.map((view) => imageCell(spec, index, view))}
        </Fragment>
      ))}

      <StepLabel garment={garment} step="mesh" label={stepLabels.mesh || 'Mesh'} help={STEP_HELP.mesh} />
      <div className="ga-step-grid-row" style={{ gridColumn: `span ${views.length}` }}>
        <GateIcon specs={MESH_CHIPS} record={mesh?.metrics} limits={limits.mesh} extra={[meshText, ...meshAttempts]} />
        <RunBadge mark={runMark(feedback, garment, order, 'mesh')} />
        <span className="ga-hint" style={{ minWidth: 0 }}>{meshText}</span>
        {meshJob ? <MeshJobLine job={meshJob} /> : null}
        {shellPiece ? (
          <span className="ga-hint">{t('Shell from the body: this piece needs no generated mesh — 0 hub jobs')}</span>
        ) : (<>
        <RunButton
          feedback={feedback}
          slot={runSlot({ step: 'mesh' })}
          disabled={busy || !garment || !cutoutsReady}
          title={garment && !cutoutsReady ? t('Run the previous step first')
            : [t(STEP_HELP.mesh), meshJob ? t('queues behind the running job') : ''].filter(Boolean).join('\n')}
          ariaLabel={`${mesh && mesh.status !== 'missing' ? t('Regenerate') : t('Generate')} · ${t('Mesh')} · ${upToText(MESH_ATTEMPTS, t)}${meshJob ? ` · ${t('queues behind the running job')}` : ''}`}
          label={mesh && mesh.status !== 'missing' ? t('Regenerate') : t('Generate')}
          onClick={() => setPickMesh(true)}
        />
        <MeshRegenerateDialog open={pickMesh} url={meshBackendsUrl}
          title={`${mesh && mesh.status !== 'missing' ? t('Regenerate') : t('Generate')} · ${t('Mesh')}`}
          onClose={() => setPickMesh(false)}
          onConfirm={(backend) => {
            setPickMesh(false)
            onRun({ step: 'mesh', force: true, ...(backend ? { backend } : {}) }, runSlot({ step: 'mesh' }))
          }} />
        <span className="ga-hint" title={t(STEP_HELP.mesh)}>
          {`${upToText(MESH_ATTEMPTS, t)} · ${t('then the fit on the CPU')}${meshJob ? ` · ${t('queues behind the running job')}` : ''}`}
        </span>
        {/* Collecting a job by its id waits for the running job (its step holds the run lock). */}
        <MeshJobFetch url={garment ? meshFetchUrl : null} disabled={busy || !!meshJob}
          disabledReason={meshJob ? t('Waits for the running mesh job of this piece') : ''} onDone={() => onMeshFetched?.()} />
        </>)}
        {meshAllowance && meshAllowance.info.mesh_shape ? (
          <MeshShapeControl itemId={meshAllowance.itemId} info={meshAllowance.info} edit={meshAllowance.edit} />
        ) : null}
        <GarmentMeshTiles view={mesh?.view} builtAt={mesh?.created_at ?? null} pieceName={pieceName}
          userAccepted={!!mesh?.user_accepted} onUse={onMeshUse} useDisabled={busy || !garment}
          allowance={meshAllowance} onDelete={onMeshDelete} onDeleteAll={onMeshDeleteAll}
          earlier={mesh?.earlier} deleteBlock={meshDeleteBlock} />
      </div>

      <StepLabel garment={garment} step="fit" label={stepLabels.fit || 'Fit'} help={STEP_HELP.fit} />
      <div className="ga-step-grid-row" style={{ gridColumn: `span ${views.length}` }}>
        <GateIcon specs={fitChips} record={fitRecord} limits={limits.fit} extra={[fitText]} />
        {!shownFit && fit?.status === 'accepted' && fit.user_accepted ? (
          // Ruling A69: the plain body's fit its checks refused, accepted by the user — as an image or a mesh.
          <span className="ga-run-badge"
            title={[t('Its checks refused it; you accepted it.'), fit.user_accepted.reason,
              fit.user_accepted.detail === fit.user_accepted.reason ? '' : fit.user_accepted.detail]
              .filter(Boolean).join('\n')}
            style={{ borderColor: 'var(--success, #3fb950)', color: 'var(--success, #3fb950)' }}>
            {t('Accepted by you')}
          </span>
        ) : null}
        {armInfo?.arm_light && armInfo.arm_light.state !== 'none' ? (
          // Ruling A47: the arm light of the fit (skin seen inside the sleeves) — the selected body's (A50b).
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap' }}
            title={armLightText(armInfo.arm_light, armInfo.numbers, t)}>
            <StepLight light={armLightColour(armInfo.arm_light)} />
            {shownFit ? `${shownFit.name}: ` : ''}{armLightShort(armInfo.arm_light, t)}
          </span>
        ) : null}
        {/* A Re-fit beside the queue — or beside the piece's own mesh job (Ruling A58) — runs now. */}
        <RunBadge mark={garment?.queue_beside ? 'generating' : runMark(feedback, garment, order, 'fit')} />
        <span className="ga-hint" style={{ minWidth: 0 }}>{fitText}</span>
        <RunButton
          feedback={feedback}
          slot={runSlot({ step: 'fit' })}
          primary={fitGate.primary}
          disabled={busy || !garment || fitGate.disabled}
          title={fitGate.reason ? t(fitGate.reason) : refitOn
            ? t('Fits the piece on the selected body shape again on the CPU — 0 hub jobs. The plain body is fitted first when its fit is due.')
            : shellPiece ? t('Makes the shell again from the body and the piece-only views, on the CPU (0 hub jobs). Piece-only views that are due (another source chosen) are made first.')
              : t(STEP_HELP.fit)}
          label={refitOn ? `${t(fitGate.label)} · ${refitOn}` : fitGate.label === SHELL_REBUILD_VIEWS
            ? `${t(fitGate.label)} · ${t('{n} hub jobs').replace('{n}', String(viewsDueJobs))}` : t(fitGate.label)}
          onClick={() => onRun(fitGate.label === SHELL_REBUILD_VIEWS ? {} : { step: 'fit', force: true })}
        />
        {garment && fitGate.reason ? <span className="ga-hint" style={WARN_HINT}>{t(fitGate.reason)}</span> : null}
      </div>
    </div>
  )
}
