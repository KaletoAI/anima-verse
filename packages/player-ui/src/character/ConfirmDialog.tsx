import { useRef } from 'react'
import type { ReactNode } from 'react'
import { useI18n } from '../I18nProvider'
import { Modal } from '../Modal'

/**
 * The one confirmation dialog — `window.confirm` is not an option here (it
 * blocks the render loop and cannot be styled or translated).
 *
 * Deliberately generic: it knows a title, a message and one confirming
 * action. Anything the caller needs to decide (what is deleted, whether the
 * action is destructive) travels in via props.
 */
export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  cancelLabel,
  confirmDisabled,
  busy,
  danger,
  onConfirm,
  onClose,
  children,
}: {
  open: boolean
  title: string
  /** The consequence, in one or two sentences — not a repeat of the title. */
  message: string
  /** Defaults to "OK"; name the action instead ("Delete") where you can. */
  confirmLabel?: string
  /** Defaults to "Cancel". */
  cancelLabel?: string
  /** While a control in `children` still needs an answer. */
  confirmDisabled?: boolean
  /** The confirmed action is running and the question stays until it is done. */
  busy?: boolean
  /** Paints the confirming button as destructive. */
  danger?: boolean
  onConfirm: () => void
  onClose: () => void
  /** Optional controls under the message (e.g. what else to delete). */
  children?: ReactNode
}) {
  const { t } = useI18n()
  // Focus lands on CANCEL, not on the confirming button: a dialog that asks
  // "really delete?" must not turn the next stray Enter into the deletion.
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  if (!open) return null

  return (
    <Modal title={title} busy={busy} onClose={onClose} initialFocus={cancelRef}
      backdropClassName="ga-confirm-backdrop" style={{ maxWidth: 420 }}
      footer={
        <>
          <button type="button" className="ga-btn ga-btn-sm" ref={cancelRef} disabled={busy} onClick={onClose}>
            {cancelLabel || t('Cancel')}
          </button>
          <button
            type="button"
            className={'ga-btn ga-btn-sm '
              + (danger ? 'ga-btn-danger' : 'ga-btn-primary')}
            disabled={busy || confirmDisabled}
            onClick={onConfirm}
          >
            {confirmLabel || t('OK')}
          </button>
        </>
      }>
      <div className="ga-hint" style={{ whiteSpace: 'pre-line' }}>{message}</div>
      {children}
    </Modal>
  )
}
