/**
 * StatePreviewRow — the state preview of the Base body tab's viewer (Ruling A66; it sat under the 3D tab's viewer
 * until then): "Preview state" with None (at rest) and each state whose bone pose moves one of the base model's
 * extension groups (`statePicker`), and the line beside it — "Preview only — nothing is saved, nothing runs.", why
 * there is nothing to pick, "Loading…" while the picked state's motion is fetched, or the error. Only renders: the
 * owner (FieldBaseBody) holds the pick, fetches the motion with a GET and hands it to the viewer.
 *
 * `compact` (user 2026-12-08: "small, inside the 3D preview"): the same pick as a small `ViewerSelect` for the
 * viewer's `viewControl` slot — the note moves into its tooltip, only "Loading…" or the error stay visible, and
 * nothing renders when there is nothing to pick.
 */
import type { ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import type { statePicker } from './baseBodyModel'
import { Loading } from '@anima/player-ui'

/** The look of a control on the 3D preview: the dark pill of the viewer's legend. */
const PILL = {
  display: 'flex', flexDirection: 'column' as const, alignItems: 'flex-end', gap: 2, padding: '2px 6px',
  borderRadius: 4, background: 'rgba(13,17,23,0.72)', color: '#e6edf3', fontSize: 11, maxWidth: 220,
}

/** A small labelled select for a 3D preview's `viewControl` slot (Model3DViewer, top right). */
export function ViewerSelect({ label, value, options, title, disabled, status, error, onChange }: {
  label: string
  value: string
  options: { value: string; label: string }[]
  title?: string
  disabled?: boolean
  /** A short status under the select ("Loading…"); `error` shows in red instead. */
  status?: ReactNode
  error?: string
  onChange: (value: string) => void
}) {
  const { t } = useI18n()
  return (
    <div className="ga-viewer-select" style={PILL} title={title}>
      <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        <span style={{ whiteSpace: 'nowrap' }}>{label}</span>
        <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)}
          style={{ fontSize: 11, padding: '0 2px', maxWidth: 130, background: 'rgba(13,17,23,0.9)', color: '#e6edf3',
            border: '1px solid var(--border, #30363d)', borderRadius: 3 }}>
          {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      </label>
      {error ? <span role="status" style={{ color: 'var(--danger, #f85149)', overflowWrap: 'anywhere' }}>
        {t('Error')}: {error}</span> : status ? <span role="status">{status}</span> : null}
    </div>
  )
}

export function StatePreviewRow({ picker, value, loading, error, onChange, compact = false }: {
  picker: ReturnType<typeof statePicker>
  value: string
  loading: boolean
  error: string
  onChange: (state: string) => void
  /** The small control inside the 3D preview (`ViewerSelect`) instead of the row under it. */
  compact?: boolean
}) {
  const { t } = useI18n()
  const hint = t('Shows the extension bones as this state moves them. Rest angle and size show at once; gravity and spring when you drag the figure or play a clip.')
  if (compact) {
    if (!picker.options.length) return null
    return (
      <ViewerSelect label={t('Preview state')} value={value} options={picker.options}
        title={[hint, picker.note].filter(Boolean).join('\n')} error={error}
        status={loading ? t('Loading…') : null} onChange={onChange} />
    )
  }
  return (
    <div className="ga-face-actions-row ga-base-state-preview" style={{ alignItems: 'center', gap: 6 }}>
      <span className="ga-hint" style={{ whiteSpace: 'nowrap' }}>{t('Preview state')}</span>
      {picker.options.length ? (
        <select className="ga-input" style={{ width: 'auto', maxWidth: 260 }} value={value}
          title={hint}
          onChange={(event) => onChange(event.target.value)}>
          {picker.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      ) : null}
      <span className="ga-hint" role="status" style={error ? { color: 'var(--danger, #f85149)', overflowWrap: 'anywhere' } : undefined}>
        {error ? `${t('Error')}: ${error}` : loading ? <Loading inline /> : picker.note}
      </span>
    </div>
  )
}
