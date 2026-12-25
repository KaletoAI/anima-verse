import { useEffect, useRef, useState } from 'react'
import { Modal } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'

/**
 * The one text-input dialog of the admin UI — the counterpart of
 * `ConfirmDialog` for the cases that need a single value from the user.
 * `window.prompt` is not an option here: it is unstyled, untranslatable and
 * in some browser configurations it is suppressed entirely, which leaves the
 * user unable to perform the action at all.
 *
 * Deliberately generic: it knows a title, a field label and one confirming
 * action. The empty value is never submitted (the confirming button stays
 * disabled), cancel and ESC drop the input.
 */
export function PromptDialog({
  open,
  title,
  label,
  message,
  initialValue,
  placeholder,
  confirmLabel,
  error,
  busy,
  onSubmit,
  onClose,
}: {
  open: boolean
  title: string
  /** The field label — what the value means ("Name"). */
  label: string
  /** Optional one-liner above the field, where the title is not enough. */
  message?: string
  /** Prefilled value; re-applied every time the dialog opens. */
  initialValue?: string
  placeholder?: string
  /** Defaults to "OK"; name the action instead ("Create") where you can. */
  confirmLabel?: string
  /** Why the last submit was refused; the caller keeps the dialog open. */
  error?: string
  /** A submit is on its way: no second one until it is answered. */
  busy?: boolean
  /** Receives the TRIMMED value; never called with an empty string. */
  onSubmit: (value: string) => void
  onClose: () => void
}) {
  const { t } = useI18n()
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [value, setValue] = useState(initialValue || '')

  // Every opening starts from the caller's value — the dialog is mounted
  // permanently and would otherwise still hold the last input.
  useEffect(() => {
    if (open) setValue(initialValue || '')
  }, [open, initialValue])

  if (!open) return null

  const trimmed = value.trim()
  const submit = () => {
    if (!trimmed || busy) return
    onSubmit(trimmed)
  }

  return (
    <Modal title={title} busy={busy} onClose={onClose} onSubmit={submit} initialFocus={inputRef}
      style={{ maxWidth: 420 }}
      footer={
        <>
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={onClose}>
            {t('Cancel')}
          </button>
          <button type="submit" className="ga-btn ga-btn-sm ga-btn-primary" disabled={!trimmed || busy}>
            {confirmLabel || t('OK')}
          </button>
        </>
      }>
      {message ? <div className="ga-hint">{message}</div> : null}
      <label className="ga-field-caption" style={{ display: 'block', marginTop: 6 }}>
        {label}
        <input ref={inputRef} className="ga-input" style={{ width: '100%' }} value={value} placeholder={placeholder}
          onChange={(e) => setValue(e.target.value)} />
      </label>
      {error ? <div className="ga-field-warn" role="alert">{error}</div> : null}
    </Modal>
  )
}
