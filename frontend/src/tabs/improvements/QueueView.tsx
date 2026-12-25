/**
 * The live queue: what the idle engine will work on, in the order it will do
 * it, with the gate that decides whether it may start at all.
 *
 * The order is the SERVER's (`GET /improvements/queue` numbers every row from
 * 1) — this view never sorts. Both feeds poll through the shared hub, so the
 * queue and its status head refresh together without two timers of their own.
 *
 * Every row carries its estimated HUB cost and the foot the total the open
 * entries still owe, so what the idle engine is about to spend is on screen
 * before it spends it.
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { useRecordDraft } from '../../lib/useDraft'
import { usePoll } from '@anima/player-ui'
import { DetailToolbar } from '../../components/DetailToolbar'
import { FilterChipRow } from '../../components/FilterChipRow'
import { clockSettings, formatDateTime, formatTime,
  useClockSettings } from '../../lib/clockFormat'
import { fetchQueue, fetchStatus, fetchTypes, saveSettings } from './api'
import { STEP_STATUS_LABELS, hubJobsText, stepStatus } from './types'
import type {
  EngineStatus, ImprovementType, QueueSnapshot,
} from './types'

const POLL_INTERVAL_MS = 5000

/** One colour per entry, so a long queue still reads as blocks of work. */
const ENTRY_COLORS = [
  '#79c0ff', '#d2a8ff', '#7ee2a8', '#e3b341',
  '#ff9ec7', '#8fd17f', '#ffae8a', '#b388ff',
]

/**
 * The colour is a property of the ENTRY, not of its place in the snapshot:
 * indexing by position would recolour the whole queue every time the head
 * entry drains. A small string hash keeps a block of work the same colour for
 * as long as it is in the queue.
 */
function colorOf(improvementId: string): string {
  let hash = 0
  for (let i = 0; i < improvementId.length; i++) {
    hash = (hash * 31 + improvementId.charCodeAt(i)) | 0
  }
  return ENTRY_COLORS[Math.abs(hash) % ENTRY_COLORS.length]
}

/** m:ss — the countdown is minutes, and a bare number of seconds is unreadable. */
function mmss(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** A system stamp (technical, not game time) rendered as a wall clock — in the
 *  configured world timezone and clock format. */
function clockTime(iso: string | null | undefined): string {
  return formatTime(iso, clockSettings())
}

/** The same stamp WITH its date, in the locale's short form — for a list that
 *  spans days, where a bare clock time cannot say which day it belongs to. The
 *  running queue keeps `clockTime`: there every stamp is from now, and the
 *  compact row must not widen. */
function clockDateTime(iso: string | null | undefined): string {
  return formatDateTime(iso, clockSettings(), { dateStyle: 'short' })
}

/** How long nobody may have used the game before the engine starts: a stored value with its own Save, which leaves the
 *  switch beside it alone. */
function IdleMinutes({ status, onSaved }: { status: EngineStatus; onSaved: () => void }) {
  const { t } = useI18n()
  const stored = useMemo(() => ({ minutes: String(status.idle_minutes) }), [status])
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id: 'idle-minutes', stored,
    save: async ({ minutes }) => {
      const wanted = Number(minutes)
      if (!minutes?.trim() || !Number.isInteger(wanted)) throw new Error(t('Idle minutes must be a whole number'))
      await saveSettings({ idle_minutes: wanted })
      return {}
    },
  })
  return (
    <>
      <label className="ga-imp-idle">
        {t('Idle minutes')}
        <input type="number" min={1} max={1440} className="ga-input" value={draft.minutes} disabled={saving}
          onChange={(e) => set({ minutes: e.target.value })} />
      </label>
      <DetailToolbar inline dirty={dirty} saving={saving} onDiscard={discard}
        onSave={() => { void save().then(onSaved) }} />
    </>
  )
}

export function QueueView() {
  // Subscribe to the shared clock settings so the stamps above re-render
  // once the server-configured format and timezone arrive.
  useClockSettings()
  const { t } = useI18n()
  const { toast } = useToast()
  const [types, setTypes] = useState<ImprovementType[]>([])
  const [entryFilter, setEntryFilter] = useState('')
  /** What the switch was set to, while its request runs. */
  const [switchedTo, setSwitchedTo] = useState<boolean | null>(null)

  const { data: snapshot, error: queueError, refresh: refreshQueue } =
    usePoll<QueueSnapshot>('improvements-queue', fetchQueue,
      { intervalMs: POLL_INTERVAL_MS })
  const { data: status, error: statusError, refresh: refreshStatus } =
    usePoll<EngineStatus>('improvements-status', fetchStatus,
      { intervalMs: POLL_INTERVAL_MS })

  /** The last failure of either feed — polling continues either way. */
  const pollError = statusError || queueError

  useEffect(() => {
    fetchTypes().then(setTypes).catch(() => setTypes([]))
  }, [])

  const typeLabel = useCallback((typeId: string) => {
    const found = types.find((x) => x.id === typeId)
    return found ? t(found.label) : typeId
  }, [types, t])

  const statusLabel = useCallback((value: string) => (
    STEP_STATUS_LABELS[value] ? t(STEP_STATUS_LABELS[value]) : value
  ), [t])

  const queue = useMemo(() => snapshot?.queue ?? [], [snapshot])
  const recent = snapshot?.recent ?? []

  /** Distinct entries in queue order — the chips AND the colour index. */
  const entries = useMemo(() => {
    const out: Array<{ value: string; label: string }> = []
    for (const row of queue) {
      if (!out.some((e) => e.value === row.improvement_id)) {
        out.push({ value: row.improvement_id, label: row.label })
      }
    }
    return out
  }, [queue])

  const visible = entryFilter
    ? queue.filter((row) => row.improvement_id === entryFilter)
    : queue

  const switchEngine = useCallback(async (enabled: boolean) => {
    setSwitchedTo(enabled)
    try {
      await saveSettings({ enabled })
      await refreshStatus()
      await refreshQueue()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setSwitchedTo(null)
    }
  }, [refreshQueue, refreshStatus, t, toast])

  // A failing feed must not leave the tab on "Loading…" forever — the poll
  // hub keeps retrying, so the message says what is wrong and stays put.
  if (!status) {
    return pollError
      ? <div className="ga-imp-error">
          {t('Error')}: {errorText(pollError)}
        </div>
      : <div className="ga-loading">{t('Loading…')}</div>
  }

  const gate = (() => {
    // Mirrors engine.RUN_NOW_OVERRIDES: these gates do not hold a forced entry.
    if (status.forced && ['active', 'disabled', 'frozen', 'paused'].includes(status.reason)) {
      return t('Run now active')
    }
    switch (status.reason) {
      // CPU-only types (needs_media false) are not held by the media switch.
      case 'media_off':
        return `${t('Media generation off')} — ${t('CPU-only entries keep running')}`
      case 'disabled': return t('Engine off')
      case 'frozen': return t('World frozen')
      case 'paused': return t('Task queue paused')
      case 'busy': return t('Step running')
      case 'active':
        return `${t('Next step allowed in')} ${mmss(status.next_allowed_in_s)}`
      default: return t('Ready to run')
    }
  })()

  const estimateHours = status.estimate_s
    ? (status.estimate_s / 3600).toFixed(1)
    : ''

  return (
    <div className="ga-page-scroll">
      {/* Data is on screen, so the list stays — but a stale feed has to say so
          rather than quietly showing the last good snapshot forever. */}
      {pollError ? (
        <div className="ga-imp-error">{t('Error')}: {errorText(pollError)}</div>
      ) : null}
      <div className="ga-imp-head">
        {/* A switch for something that is running, so it acts at once — not a state-labelled button: the old label
            read as a status ("Engine off") and nobody clicked it. */}
        <label className="ga-imp-switch">
          <input type="checkbox" checked={switchedTo ?? status.enabled} disabled={switchedTo !== null}
            onChange={(e) => { void switchEngine(e.target.checked) }} />
          {' '}{t('Engine')}
        </label>
        <IdleMinutes status={status} onSaved={() => { void refreshStatus() }} />
        <span className="ga-form-hint">
          {t('Idle since')} {mmss(status.idle_seconds)} · {gate}
        </span>
        {status.validity_held ? (
          <span className="ga-form-hint"
            title={t('Standing entries still add new steps; wrong steps and their files are removed once this ends. Entries started with Run now and Remove invalid in Entries are not held.')}>
            {status.validity_held === 'frozen'
              ? t('Invalid-step check waits while the world is frozen')
              : t('Invalid-step check waits while the task queue is paused')}
          </span>
        ) : null}
      </div>

      {status.running_step ? (
        <div className="ga-imp-running">
          <span className="ga-status-ok">{t('Step running')}</span>{' '}
          {status.running_step.candidate_label || status.running_step.candidate_key}
          {status.running_step.started_at
            ? <span className="ga-list-row-sub">
                {clockTime(status.running_step.started_at)}
              </span>
            : null}
        </div>
      ) : null}

      {/* An active filter keeps the row visible even when its entry was the
          last one left — otherwise the "All" chip disappears with it and the
          view stays filtered with no way back. */}
      {entries.length > 1 || entryFilter ? (
        <div className="ga-imp-filter">
          <FilterChipRow allLabel={t('All')} value={entryFilter}
            options={entries} onChange={setEntryFilter} />
        </div>
      ) : null}

      <ul className="ga-list">
        {visible.length === 0 ? (
          <li className="ga-list-empty">{t('Nothing queued')}</li>
        ) : visible.map((row) => (
          <li key={`${row.improvement_id}:${row.candidate_key}`}
            className="ga-list-row">
            <span className="ga-list-row-main">
              <span className="ga-list-row-sub">{row.pos}.</span>
              <span className="ga-imp-dot"
                style={{ background: colorOf(row.improvement_id) }} />
              <span>{row.label}</span>
              <span className="ga-list-row-sub">{typeLabel(row.type_id)}</span>
              <span className="ga-list-row-sub">
                {row.candidate_label || row.candidate_key}
              </span>
              <span className="ga-list-row-sub" title={row.note || ''}>
                {hubJobsText(row.hub_jobs, t)}
              </span>
            </span>
            <span className={row.status === 'running'
              ? 'ga-status-ok' : 'ga-status-paused'}>
              {statusLabel(row.status)}
            </span>
          </li>
        ))}
      </ul>

      <div className="ga-imp-foot">
        <span>{t('{n} steps pending').replace('{n}',
          String(status.pending_total))}</span>
        <span>
          {status.pending_hub_jobs === null
            ? t('hub jobs unknown')
            : t('≈ {n} hub jobs').replace('{n}',
              String(status.pending_hub_jobs))}
        </span>
        {estimateHours
          ? <span>{t('~{h} h estimated').replace('{h}', estimateHours)}</span>
          : null}
      </div>

      {recent.length ? (
        <div className="ga-imp-recent">
          <div className="ga-form-section-label">{t('Recently finished')}</div>
          <ul className="ga-list">
            {recent.map((row) => (
              <li key={`${row.improvement_id}:${row.candidate_key}`}
                className="ga-list-row">
                <span className="ga-list-row-main">
                  <span>{row.label}</span>
                  <span className="ga-list-row-sub">
                    {row.candidate_label || row.candidate_key}
                  </span>
                  {row.error
                    ? <span className="ga-list-row-sub">{row.error}</span>
                    : null}
                </span>
                <span className={row.status === 'done' || row.status === 'fulfilled'
                  ? 'ga-status-ok' : 'ga-status-paused'}>
                  {statusLabel(stepStatus(row))} {clockDateTime(row.finished_at)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
