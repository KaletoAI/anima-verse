/** Shared frame and submission lifecycle for the slim player dialogs. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useI18n } from './I18nProvider'
import { Modal } from './Modal'
import { useDiscardQuestion } from './useDiscardQuestion'

export function PlayerDialogFrame({ title, action, disabled, dirty, pending = false, onSubmit, onClose, children }: {
  title: string; action: string; disabled: boolean; pending?: boolean
  /** Something was typed: closing asks first. */
  dirty: boolean
  onSubmit: () => void | Promise<void>; onClose: () => void; children: ReactNode
}) {
  const { t } = useI18n()
  const { guard, dialog: discardDialog } = useDiscardQuestion(() => dirty)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const alive = useRef(true)
  const submitting = useRef(false)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const locked = busy || pending
  const submit = async () => {
    if (disabled || locked || submitting.current) return
    submitting.current = true
    setBusy(true)
    setError('')
    try {
      await onSubmit()
      if (alive.current) onClose()
    } catch (err) {
      if (alive.current) setError(err instanceof Error ? err.message : t('Generation failed.'))
    } finally {
      submitting.current = false
      if (alive.current) setBusy(false)
    }
  }
  return (
    <>
      <Modal title={title} busy={locked} onClose={() => guard(onClose)} onSubmit={() => { void submit() }} style={{ maxWidth: 520 }}
        footer={
          <>
            <button type="button" className="ga-btn" disabled={locked} onClick={() => guard(onClose)}>{t('Cancel')}</button>
            <button type="submit" className="player-btn-primary" disabled={disabled || locked}>
              {busy ? t('Generating…') : action}
            </button>
          </>
        }>
        <fieldset disabled={locked} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
          {children}
        </fieldset>
        {error && <div className="player-photo-hint" role="alert">{error}</div>}
      </Modal>
      {discardDialog}
    </>
  )
}
