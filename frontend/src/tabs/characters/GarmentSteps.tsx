/**
 * GarmentSteps — the building blocks the step views of a garment share
 * (GarmentStepGrid, FootwearSteps, WardrobeGarment, FieldHairstyles, the fit
 * switches): the run button, the state badge, the sticky status line, the
 * gate chips, the numbers of an attempt, the failure block and the refit
 * notice. Every chip's LIMIT comes from the server (the gate constants,
 * `limits` of GET /characters/{n}/hair or /characters/{n}/garments/{item});
 * this module only knows which number of a record a chip shows and how it
 * reads.
 *
 * Runs go through the caller (`onRun` → POST
 * /characters/{n}/garments/{item}/run {step?, view?, force?}, useGarmentRun).
 * A click answers on the clicked button at once ("Starting…" while the POST
 * is in flight, a refusal beside it); the targeted tile then carries its run
 * state (Queued / Generating… / Will be redone — `runMark`) and the panel's
 * sticky status line (RunStatusLine) says what the item waits for.
 */
import { cpuProgressText, type CpuProgress } from '../../lib/cpuProgress'
import type { CSSProperties } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { clockSettings, formatDateTime, useClockSettings } from '../../lib/clockFormat'
import {
  ERROR_STYLE, ROW, chipResults, flatFit, num, queueText,
} from './garmentStyle'
import type { ChipSpec, GarmentRunBody } from './garmentStyle'
import type {
  GarmentImageStep, GarmentInfo, GarmentRunState, GateLimit, GateRecord, RunFeedback, RunMark,
} from './useGarment'

const MARK_LABELS: Record<Exclude<RunMark, null>, string> = {
  queued: 'Queued',
  generating: 'Generating…',
  redo: 'Will be redone',
}

const MARK_COLORS: Record<Exclude<RunMark, null>, string> = {
  queued: 'var(--accent, #6aa9ff)',
  generating: 'var(--accent, #6aa9ff)',
  redo: 'var(--warning, #d29922)',
}

/** The run state of a targeted tile/step: a small pill. */
export function RunBadge({ mark, title }: { mark: RunMark; title?: string }) {
  const { t } = useI18n()
  if (!mark) return null
  return (
    <span className={`ga-run-badge${mark === 'generating' ? ' ga-run-badge-live' : ''}`} title={title}
      style={{ borderColor: MARK_COLORS[mark], color: MARK_COLORS[mark] }}>
      {t(MARK_LABELS[mark])}
    </span>
  )
}

/** A run button: "Starting…" while its own POST is in flight (every run
 *  button waits meanwhile), the server's refusal right beside it. */
export function RunButton({ feedback, slot, label, disabled, title, ariaLabel, style, primary,
  startingLabel, onClick }: {
  feedback?: RunFeedback
  slot: string
  label: string
  /** Shown instead of "Starting…" (an icon button stays narrow). */
  startingLabel?: string
  disabled?: boolean
  title?: string
  ariaLabel?: string
  style?: CSSProperties
  primary?: boolean
  onClick: () => void
}) {
  const { t } = useI18n()
  const starting = feedback?.pending === slot
  const refused = feedback?.refused?.slot === slot ? feedback.refused : null
  return (
    <>
      <button
        type="button"
        className={`ga-btn ga-btn-sm${primary ? ' ga-btn-primary' : ''}`}
        style={style}
        disabled={disabled || feedback?.pending != null}
        title={title}
        aria-label={ariaLabel}
        aria-busy={starting || undefined}
        onClick={onClick}
      >
        {starting ? (startingLabel ?? t('Starting…')) : label}
      </button>
      {refused ? (
        <div className="ga-hint" role="status" style={{ ...ERROR_STYLE, flexBasis: '100%' }} title={refused.message}>
          {t('Error')}: {refused.message}
        </div>
      ) : null}
    </>
  )
}

/** The panel's status line while the item runs or waits — sticky, so it
 *  stays in view while the steps scroll: Starting… / Queued (behind the
 *  character's other runs) / Running: <step>, with the start time. While
 *  the item's run WAITS (`queue_position`), a Cancel button takes it out of
 *  the queue (`onCancel`, useGarmentRun's cancel); (A191) while it RUNS the
 *  same button stops it — its render and a hub job are cancelled. */
export function RunStatusLine({ garment, feedback, stepLabels, bare = false, onCancel, live }: {
  garment: GarmentRunState | null
  /** A194: the live CPU line of the step in flight ("Stage · i/n · 42 s"), null when it reports nothing. */
  live?: CpuProgress | null
  feedback?: RunFeedback
  stepLabels: Record<string, string>
  /** Inline in a header: no sticky box of its own. */
  bare?: boolean
  onCancel?: () => void
}) {
  useClockSettings()
  const { t } = useI18n()
  const running = garment?.running_step || null
  if (!running && feedback?.pending == null) return null
  const target = feedback?.target
  const requested = target?.step
    ? `${t(stepLabels[target.step] || target.step)}${target.view
      ? ` · ${target.view === 'front' ? t('Front view') : t('Back view')}` : ''}`
    : ''
  const cancel = feedback?.cancel
  const waits = running === 'queued' && typeof garment?.queue_position === 'number'
  let text: string
  if (cancel?.done) {
    text = t('Cancelled')
  } else if (!running) {
    text = t('Starting…')
  } else if (running === 'queued') {
    text = queueText(garment, feedback, stepLabels, t)
  } else {
    text = `${t('Running')}: ${t(stepLabels[running] || running)}${live ? ` — ${cpuProgressText(live, t)}` : ''}`
  }
  return (
    <div className={bare ? 'ga-hint ga-run-status-bare' : 'ga-hint ga-run-status'} role="status">
      {running ? <RunBadge mark={running === 'queued' ? 'queued' : 'generating'} /> : null}
      <span style={{ flex: '1 1 0', minWidth: 0 }}>
        {cancel?.done ? text : [
          text,
          requested ? `${t('Requested')}: ${requested}` : '',
          running && garment?.started_at ? `${t('started')} ${formatDateTime(garment.started_at, clockSettings())}` : '',
        ].filter(Boolean).join(' · ')}
      </span>
      {onCancel && (waits || (running && running !== 'queued')) && !cancel?.done ? (
        <button type="button" className="ga-btn ga-btn-sm" disabled={cancel?.pending}
          aria-busy={cancel?.pending || undefined}
          title={waits ? t('Removes this waiting run from the queue — nothing of it has started')
            : t('Stops this run: its image or mesh job is cancelled (on the hub too); what it made so far stays')}
          onClick={onCancel}>
          {cancel?.pending ? t('Cancelling…') : t('Cancel')}
        </button>
      ) : null}
      {cancel?.error ? (
        <span style={{ ...ERROR_STYLE, flexBasis: '100%' }} title={cancel.error}>{t('Error')}: {cancel.error}</span>
      ) : null}
    </div>
  )
}

export function GateChips({ specs, record, limits, view }: {
  specs: ChipSpec[]
  record: Record<string, unknown> | null | undefined
  limits: Record<string, GateLimit> | undefined
  view?: string
}) {
  const { t } = useI18n()
  const chips = chipResults(specs, record, limits, view)
  if (!chips.length) return null
  return (
    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 4 }}>
      {chips.map((c) => {
        const color = c.ok === null ? 'var(--border, #30363d)' : c.ok ? 'var(--success, #3fb950)' : 'var(--danger, #f85149)'
        return (
          <span
            key={c.key}
            title={c.na ? t('Not measurable on this fit (no shaft ring above the ankle band)')
              : c.lim ? `${t('Limit')}: ${c.lim}` : t('Reported, not gated')}
            style={{
              display: 'inline-block',
              padding: '1px 6px',
              borderRadius: 10,
              border: `1px solid ${color}`,
              color: c.ok === false ? 'var(--danger, #f85149)' : undefined,
              fontSize: '0.85em',
              whiteSpace: 'nowrap',
            }}
          >
            {t(c.label)} {c.na ? t('n/a') : c.shown}{c.lim ? ` (${c.lim})` : ''}
          </span>
        )
      })}
    </div>
  )
}

/** Every number and reason of one gate record — the generic list for
 *  refused attempts (both attempts' numbers, plan review focus 5). */
export function RecordNumbers({ label, record }: { label: string; record: unknown }) {
  if (!record || typeof record !== 'object') return null
  const rec = record as GateRecord
  const numbers = Object.entries(rec)
    .filter(([, v]) => typeof v === 'number')
    .map(([k, v]) => `${k} ${Number.isInteger(v) ? v : (v as number).toFixed(4)}`)
  const reasons = Array.isArray(rec.reasons) ? rec.reasons : []
  return (
    <div className="ga-hint" style={{ overflowWrap: 'anywhere' }}>
      <strong>{label}</strong>{numbers.length ? ` — ${numbers.join(' · ')}` : ''}
      {reasons.map((r) => <div key={r} style={ERROR_STYLE}>{r}</div>)}
    </div>
  )
}

/** The gate records of a failure, labelled: per attempt, per view (the
 *  front/back pair check) or the single record of the failed step (the
 *  fit) under `stepLabel`. */
function failureRecords(gates: Record<string, unknown> | null, t: (s: string) => string,
  stepLabel: string): Array<[string, unknown]> {
  if (!gates) return []
  if (Array.isArray(gates.attempts)) {
    return (gates.attempts as GateRecord[]).map((r, i) => [`${t('Attempt')} ${num(r?.attempt) ?? i + 1}`, flatFit(r)])
  }
  if (gates.front || gates.back) {
    return [[t('Front view'), gates.front], [t('Back view'), gates.back]]
  }
  if (gates.metrics && typeof gates.metrics === 'object') {
    return [[stepLabel, { ...(gates.metrics as object), reasons: gates.reasons }]]
  }
  return [[t('Gate'), gates]]
}

/** The failed step with its error and the numbers of the refused attempts. */
export function GarmentFailure({ garment, stepLabels }: {
  garment: GarmentRunState | null
  stepLabels: Record<string, string>
}) {
  const { t } = useI18n()
  if (!garment?.failed || garment.running_step) return null
  const failures = failureRecords(garment.failed.gates, t, t(stepLabels[garment.failed.step] || garment.failed.step))
  return (
    <div>
      <div className="ga-hint" style={ERROR_STYLE}>
        {t('Failed')} · {t(stepLabels[garment.failed.step] || garment.failed.step)}: {garment.failed.error}
      </div>
      {failures.length ? (
        <details>
          <summary className="ga-hint" style={{ cursor: 'pointer' }}>
            {t('Numbers of the refused attempts')} ({failures.length})
          </summary>
          {failures.map(([label, record]) => (
            <RecordNumbers key={label} label={label} record={record} />
          ))}
        </details>
      ) : null}
    </div>
  )
}

/** The piece was refitted from images + mesh made on the previous base
 *  body (server `garment_source`: new base images refit the existing piece
 *  on the CPU first; `garment.refit`). Re-render = an explicit run of the
 *  chain's first step: the copied images go and the chain renders anew
 *  (queued behind the character's other runs, cancellable like any run). */
export function RefitNotice({ garment, feedback, busy, onRun }: {
  garment: GarmentInfo | null
  feedback?: RunFeedback
  busy: boolean
  onRun: (body: GarmentRunBody, slot?: string) => void
}) {
  const { t } = useI18n()
  const refit = garment?.refit
  if (!refit) return null
  const reg = refit.registration
  const detail = reg && reg.shift != null && reg.scale != null
    ? t('Aligned to the new base: shift {shift} %, scale {scale}')
      .replace('{shift}', (reg.shift * 100).toFixed(1)).replace('{scale}', reg.scale.toFixed(3))
    : ''
  const title = refit.taken_from
    ? t('The images and the mesh of {name} were copied and fitted onto this body — no new images were rendered.').replace('{name}', refit.taken_from)
    : t('The images and the mesh were made on the previous base body and fitted onto the new one — no new images were rendered.')
  return (
    <div style={{ ...ROW, gap: 8, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--accent, #6aa9ff)' }}>
      <span title={title}>{refit.taken_from
        ? t('Taken from {name}').replace('{name}', refit.taken_from) : t('Refitted from the previous base')}</span>
      {detail ? <span className="ga-hint">{detail}</span> : null}
      <RunButton feedback={feedback} slot="rerender" disabled={busy}
        onClick={() => onRun({ step: refit.first_step, force: true, chain: true }, 'rerender')}
        title={t('Renders the images and the mesh on the current base body; the refitted piece stays in use until then.')}
        label={t('Re-render')} />
    </div>
  )
}

/** One image step of the chain in its order, with the chips of its gate. */
export interface ImageStepSpec {
  step: GarmentImageStep
  chips?: ChipSpec[]
}
