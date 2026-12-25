import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../I18nProvider'

/**
 * The one confirmation dialog of the admin UI — `window.confirm` is not an
 * option here (it blocks the render loop and cannot be styled or translated).
 * Rendered via createPortal so it also works inside the /play grid layout,
 * where a modal nested in a react-grid-layout item ends up as an empty
 * floating window.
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
  confirmDisabled,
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
  /** While a control in `children` still needs an answer. */
  confirmDisabled?: boolean
  /** Paints the confirming button as destructive. */
  danger?: boolean
  onConfirm: () => void
  onClose: () => void
  /** Optional controls under the message (e.g. what else to delete). */
  children?: ReactNode
}) {
  const { t } = useI18n()
  const cancelRef = useRef<HTMLButtonElement | null>(null)

  // The key press that opened the question (a dialog that asks before Esc closes it) still travels to the document when
  // the listener below is added, and would answer it. Only a press made after the opening counts.
  const openedAt = useRef(0)
  useEffect(() => { if (open) openedAt.current = performance.now() }, [open])

  // ESC closes; lock body scroll while open.
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      // Esc answers this question only; the dialog behind it (it listens on the window) stays open.
      e.stopPropagation()
      if (!e.repeat && e.timeStamp > openedAt.current) onClose()
    }
    document.addEventListener('keydown', onKey)
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = prev
    }
  }, [open, onClose])

  // Focus lands on CANCEL, not on the confirming button: a dialog that asks
  // "really delete?" must not turn the next stray Enter into the deletion.
  useEffect(() => {
    if (open) cancelRef.current?.focus()
  }, [open])

  if (!open) return null

  return createPortal(
    <div className="ga-modal-backdrop ga-confirm-backdrop" onClick={onClose}>
      <div
        className="ga-modal"
        role="dialog"
        aria-label={title}
        style={{ maxWidth: 420 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="ga-modal-header">
          <span>{title}</span>
          <button type="button" className="ga-modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="ga-modal-body">
          <div className="ga-hint" style={{ whiteSpace: 'pre-line' }}>{message}</div>
          {children}
        </div>
        <div
          className="ga-modal-footer"
          style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}
        >
          <button type="button" className="ga-btn ga-btn-sm" ref={cancelRef}
            onClick={onClose}>
            {t('Cancel')}
          </button>
          <button
            type="button"
            className={'ga-btn ga-btn-sm '
              + (danger ? 'ga-btn-danger' : 'ga-btn-primary')}
            disabled={confirmDisabled}
            style={confirmDisabled ? { opacity: 0.45, cursor: 'not-allowed' } : undefined}
            onClick={onConfirm}
          >
            {confirmLabel || t('OK')}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  )
}
