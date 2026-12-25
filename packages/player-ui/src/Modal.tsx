import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, FormEvent, MouseEvent, ReactNode, RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from './I18nProvider'
import { modalStack } from './modalStack'

/** A title that is more than a word needs its own spoken name. */
type ModalTitle = { title: string; label?: string } | { title: ReactNode; label: string }

/**
 * The one dialog of Game-Admin and the HUD. Mounted = open; every dialog is built from it
 * (`scripts/smoke_one_dialog.mjs` refuses another frame).
 *
 *   {open ? <Modal title={t('New event')} busy={saving} onClose={close}
 *     footer={<><button …>{t('Cancel')}</button><button …>{t('Create')}</button></>}>…</Modal> : null}
 *
 * It stands in document.body (a panel of the page grid would clip it). Escape, the × and a click beside the box all call
 * `onClose`; while `busy` none of them does. The focus goes into the dialog, stays there and returns when it closes.
 * Of several open dialogs only the last one opened answers the keyboard.
 *
 * A dialog that holds edits asks before they are lost (`useDiscardQuestion`; in Game-Admin `useDiscardGuard(dirty)`):
 *
 *   const { guard, dialog } = useDiscardQuestion(() => dirty)
 *   <><Modal … onClose={() => guard(onClose)}>…</Modal>{dialog}</>
 *
 * A control inside that needs Escape for itself (an open list, an armed tool) calls `preventDefault()` on the key.
 */
export function Modal({
  title, label, onClose, busy = false, footer, children, onSubmit, initialFocus,
  style, className, backdropClassName, bodyClassName, bodyStyle, actions,
}: ModalTitle & {
  onClose: () => void
  /** A request is on its way: the dialog stays until it is answered. */
  busy?: boolean
  footer?: ReactNode
  children?: ReactNode
  /** The box becomes a form: Enter in a field and a submit button both end here. */
  onSubmit?: () => void
  /** What gets the focus first; default: the first control of the body, else of the footer. */
  initialFocus?: RefObject<HTMLElement | null>
  /** Of the box, mostly its `maxWidth`. */
  style?: CSSProperties
  className?: string
  backdropClassName?: string
  bodyClassName?: string
  bodyStyle?: CSSProperties
  /** Controls in the header, before the ×. */
  actions?: ReactNode
}) {
  const { t } = useI18n()
  const box = useRef<HTMLElement | null>(null)
  // Read while rendering: an `autoFocus` inside takes the focus before any effect runs.
  const [opener] = useState(() => document.activeElement as HTMLElement | null)
  const live = useRef({ onClose, busy })
  live.current = { onClose, busy }
  const first = useRef(initialFocus)
  const close = () => { if (!live.current.busy) live.current.onClose() }
  const closeRef = useRef(close)
  closeRef.current = close

  useEffect(() => modalStack.open({
    box: box.current as HTMLElement, opener, initial: first.current?.current ?? null, close: () => closeRef.current(),
  }), [opener])

  // Pressed AND released beside the box: a text selection that ends outside is no way out.
  const pressedBeside = useRef(false)
  const content = (
    <>
      <div className="ga-modal-header">
        <span>{title}</span>
        {actions}
        <button type="button" className="ga-modal-close" aria-label={t('Close')} title={t('Close')}
          disabled={busy} onClick={close}>×</button>
      </div>
      <div className={bodyClassName ? `ga-modal-body ${bodyClassName}` : 'ga-modal-body'} style={bodyStyle}>{children}</div>
      {footer ? <div className="ga-modal-footer">{footer}</div> : null}
    </>
  )
  const frame = {
    className: className ? `ga-modal ${className}` : 'ga-modal',
    role: 'dialog', 'aria-modal': true, 'aria-label': label ?? (typeof title === 'string' ? title : undefined),
    'aria-busy': busy || undefined, tabIndex: -1, style,
  } as const
  return createPortal(
    <div className={backdropClassName ? `ga-modal-backdrop ${backdropClassName}` : 'ga-modal-backdrop'}
      onMouseDown={(e: MouseEvent) => { pressedBeside.current = e.target === e.currentTarget }}
      onClick={(e: MouseEvent) => {
        // React carries the events of a portal to the page component that opened it.
        e.stopPropagation()
        if (e.target === e.currentTarget && pressedBeside.current) close()
      }}
      onDoubleClick={(e: MouseEvent) => e.stopPropagation()}
      onSubmit={(e: FormEvent) => e.stopPropagation()}>
      {onSubmit ? (
        <form {...frame} ref={(node) => { box.current = node }}
          onSubmit={(e: FormEvent) => { e.preventDefault(); if (!busy) onSubmit() }}>{content}</form>
      ) : <div {...frame} ref={(node) => { box.current = node }}>{content}</div>}
    </div>,
    document.body,
  )
}
