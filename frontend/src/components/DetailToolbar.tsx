import { useState, type ReactNode } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'

/**
 * Sticky action bar at the top of the detail column. Save, Cancel and
 * Delete (or any extra) live here so they stay visible while the user
 * scrolls through long forms.
 *
 *   <DetailToolbar onSave={save} onCancel={cancel} onDelete={remove} />
 *
 * Pass `disabled` to gate every button (e.g. while saving), `saveDisabled` to gate Save alone (e.g. nothing to
 * save). `dirty` says the form
 * holds edits that were never saved (`lib/useDraft`): Save is highlighted,
 * a marker says so, and Cancel asks before it discards them. `extra` slots in
 * additional context-specific buttons (e.g. "Remove override"). `title`
 * shows up on the left so the user always sees what's being edited.
 */
/**
 * `storage` reflects where the entry currently lives. The Move button
 * sends the entry to the OPPOSITE store and the label adapts:
 *   storage=world  → "Move to shared"
 *   storage=shared → "Move to world"
 */
export type Storage = 'world' | 'shared' | 'world override'

export function DetailToolbar({
  title,
  saveLabel,
  cancelLabel,
  deleteLabel,
  onSave,
  onCancel,
  onDelete,
  onMove,
  storage,
  disabled,
  saveDisabled,
  dirty,
  extra,
  iconOnly,
  tabs,
}: {
  title?: ReactNode
  saveLabel?: string
  cancelLabel?: string
  deleteLabel?: string
  onSave?: () => void
  onCancel?: () => void
  onDelete?: () => void
  onMove?: (target: 'world' | 'shared') => void
  storage?: Storage
  disabled?: boolean
  saveDisabled?: boolean
  dirty?: boolean
  extra?: ReactNode
  iconOnly?: boolean
  tabs?: ReactNode
}) {
  const { t } = useI18n()
  const [askCancel, setAskCancel] = useState(false)
  const isShared = storage === 'shared'
  const moveTarget: 'world' | 'shared' = isShared ? 'world' : 'shared'
  const moveLabel = isShared ? t('Move to world') : t('Move to shared')
  const saveText = saveLabel ?? t('Save')
  const cancelText = cancelLabel ?? t('Cancel')
  const deleteText = deleteLabel ?? t('Delete')
  return (
    <div className="ga-detail-toolbar">
      {onSave ? (
        <button className={`ga-btn ga-btn-primary ga-btn-sm${dirty ? ' ga-btn-dirty' : ''}`}
          onClick={onSave} disabled={disabled || saveDisabled}
          title={iconOnly ? saveText : undefined}
          aria-label={iconOnly ? saveText : undefined}>
          {iconOnly ? '💾' : saveText}
        </button>
      ) : null}
      {dirty ? (
        <span className="ga-dirty-marker" role="status"
          title={iconOnly ? t('Unsaved changes') : undefined}>
          {iconOnly ? '●' : `● ${t('Unsaved changes')}`}
        </span>
      ) : null}
      {onCancel ? (
        <button className="ga-btn ga-btn-sm" disabled={disabled}
          title={iconOnly ? cancelText : undefined}
          aria-label={iconOnly ? cancelText : undefined}
          onClick={() => { if (dirty) setAskCancel(true); else onCancel() }}>
          {iconOnly ? '✕' : cancelText}
        </button>
      ) : null}
      {extra}
      {onMove ? (
        <button
          className="ga-btn ga-btn-sm"
          onClick={() => onMove(moveTarget)}
          disabled={disabled}
          title={moveLabel}
          aria-label={iconOnly ? moveLabel : undefined}
        >
          {iconOnly ? '⇄' : moveLabel}
        </button>
      ) : null}
      {onDelete ? (
        <button className="ga-btn ga-btn-danger ga-btn-sm" onClick={onDelete} disabled={disabled}
          title={iconOnly ? deleteText : undefined}
          aria-label={iconOnly ? deleteText : undefined}>
          {iconOnly ? '🗑' : deleteText}
        </button>
      ) : null}
      {tabs ? (
        <>
          <span aria-hidden className="ga-detail-toolbar-sep" />
          {tabs}
        </>
      ) : null}
      {title ? <span className="ga-detail-toolbar-title">{title}</span> : null}
      <ConfirmDialog open={askCancel} title={t('Discard unsaved changes?')}
        message={t('The open entry has changes that were never saved. Continuing discards them.')}
        confirmLabel={t('Discard')} danger
        onConfirm={() => { setAskCancel(false); onCancel?.() }}
        onClose={() => setAskCancel(false)} />
    </div>
  )
}
