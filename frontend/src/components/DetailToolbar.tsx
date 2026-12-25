import { useState, type ReactNode } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'

/**
 * The one bar of an editor: Save, "● Unsaved changes", Discard changes, Delete (or any extra). Sticky at the top of the
 * detail column, so it stays visible while the user scrolls through long forms; `inline` is the same bar inside a
 * panel or a dialog.
 *
 *   <DetailToolbar dirty={dirty} saving={saving} onSave={save} onDiscard={discard} onDelete={remove} />
 *
 * `dirty` says whether the form holds edits that were never saved (`lib/useDraft`): clean, Save and Discard changes rest;
 * edited, Save is highlighted and the marker stands beside it. A form that does not know leaves `dirty` out, and Save
 * stays on. `disabled` gates every button, `saveDisabled` Save alone (e.g. an invalid field), `saving` gates the bar
 * and says so.
 *
 * The words are fixed, so every editor says the same: `saveKind` "create" is for a new record, "blender" for a save that
 * needs a Blender run, `count` is the number of unsaved fields. `onDiscard` goes back to what is stored; `onCancel`
 * closes the form. Both ask before edits are lost, only the inline Discard changes acts at once: its few fields are in
 * view. `extra` slots in additional context-specific buttons (e.g. "Remove override"). `title` shows what is being edited.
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
  saveKind,
  count,
  deleteLabel,
  onSave,
  onDiscard,
  onCancel,
  onDelete,
  onMove,
  storage,
  disabled,
  saveDisabled,
  saving,
  dirty,
  extra,
  iconOnly,
  inline,
  tabs,
}: {
  title?: ReactNode
  saveKind?: 'create' | 'blender'
  count?: number
  deleteLabel?: string
  onSave?: () => void
  onDiscard?: () => void
  onCancel?: () => void
  onDelete?: () => void
  onMove?: (target: 'world' | 'shared') => void
  storage?: Storage
  disabled?: boolean
  saveDisabled?: boolean
  saving?: boolean
  dirty?: boolean
  extra?: ReactNode
  iconOnly?: boolean
  inline?: boolean
  tabs?: ReactNode
}) {
  const { t } = useI18n()
  /** What the question "discard?" stands before. */
  const [asking, setAsking] = useState<(() => void) | null>(null)
  const leave = (run: () => void) => { if (dirty) setAsking(() => run); else run() }
  const off = disabled || saving
  const isShared = storage === 'shared'
  const moveTarget: 'world' | 'shared' = isShared ? 'world' : 'shared'
  const moveLabel = isShared ? t('Move to world') : t('Move to shared')
  const saveText = saving ? t('Saving…')
    : saveKind === 'create' ? t('Create')
      : saveKind === 'blender' ? t('Save (Blender run)')
        : count ? t('Save ({n})').replace('{n}', String(count)) : t('Save')
  const discardText = t('Discard changes')
  const cancelText = t('Cancel')
  const deleteText = deleteLabel ?? t('Delete')
  return (
    <div className={inline ? 'ga-inline-toolbar' : 'ga-detail-toolbar'}>
      {onSave ? (
        <button type="button" className={`ga-btn ga-btn-primary ga-btn-sm${dirty ? ' ga-btn-dirty' : ''}`}
          onClick={onSave} disabled={off || saveDisabled || dirty === false}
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
      {onDiscard ? (
        <button type="button" className="ga-btn ga-btn-sm" disabled={off || dirty === false}
          title={iconOnly ? discardText : t('Back to the saved values')}
          aria-label={iconOnly ? discardText : undefined}
          onClick={() => { if (inline) onDiscard(); else leave(onDiscard) }}>
          {iconOnly ? '↶' : discardText}
        </button>
      ) : null}
      {onCancel ? (
        <button type="button" className="ga-btn ga-btn-sm" disabled={off}
          title={iconOnly ? cancelText : undefined}
          aria-label={iconOnly ? cancelText : undefined}
          onClick={() => leave(onCancel)}>
          {iconOnly ? '✕' : cancelText}
        </button>
      ) : null}
      {extra}
      {onMove ? (
        <button
          type="button"
          className="ga-btn ga-btn-sm"
          onClick={() => onMove(moveTarget)}
          disabled={off}
          title={moveLabel}
          aria-label={iconOnly ? moveLabel : undefined}
        >
          {iconOnly ? '⇄' : moveLabel}
        </button>
      ) : null}
      {onDelete ? (
        <button type="button" className="ga-btn ga-btn-danger ga-btn-sm" onClick={onDelete} disabled={off}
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
      <ConfirmDialog open={asking !== null} title={t('Discard unsaved changes?')}
        message={t('The open entry has changes that were never saved. Continuing discards them.')}
        confirmLabel={t('Discard')} danger
        onConfirm={() => { setAsking(null); asking?.() }}
        onClose={() => setAsking(null)} />
    </div>
  )
}
