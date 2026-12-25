import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from './I18nProvider'
import { NOTE_MS, addToast, visibleToasts, type ToastEntry, type ToastKind } from './toastStack'

interface ToastValue {
  toast: (msg: string, kind?: ToastKind) => void
}

const ToastContext = createContext<ToastValue | null>(null)

/**
 * The messages at the edge of the screen. They stack; a note or a success goes by itself. An error stays until it is
 * closed (it often carries the reason of a refusal, which must be readable and copyable), unless the host gives it a
 * time with `errorMs`: over a running game nobody comes to close it. Rules: `toastStack.ts`.
 * They stand in document.body, above every dialog and picture view: a failure behind an open one must be seen.
 */
export function ToastProvider({ children, errorMs }: {
  children: ReactNode
  /** How long an error stays; without it, until it is closed. */
  errorMs?: number
}) {
  const { t } = useI18n()
  const [list, setList] = useState<ToastEntry[]>([])
  const nextId = useRef(0)

  const close = useCallback((id: number) => {
    setList((prev) => prev.filter((entry) => entry.id !== id))
  }, [])

  const toast = useCallback((msg: string, kind: ToastKind = 'info') => {
    const id = ++nextId.current
    setList((prev) => addToast(prev, msg, kind, id))
    const stays = kind === 'error' ? errorMs : NOTE_MS
    if (stays) setTimeout(() => close(id), stays)
  }, [close, errorMs])

  const value = useMemo(() => ({ toast }), [toast])
  const { shown, waiting } = visibleToasts(list)
  return (
    <ToastContext.Provider value={value}>
      {children}
      {shown.length ? createPortal(
        <div className="ga-toasts">
          {waiting ? (
            <div className="ga-toast">
              <span>{t('{n} more').replace('{n}', String(waiting))}</span>
              <button type="button" className="ga-toast-close" onClick={() => setList([])}>{t('Close all')}</button>
            </div>
          ) : null}
          {shown.map((entry) => (
            <div key={entry.id} className={`ga-toast ga-toast-${entry.kind}`} role={entry.kind === 'error' ? 'alert' : 'status'}>
              <span className="ga-toast-text">{entry.msg}</span>
              {entry.count > 1 ? <span className="ga-toast-count">×{entry.count}</span> : null}
              {entry.kind === 'error' ? (
                <button type="button" className="ga-toast-close" aria-label={t('Close')} title={t('Close')}
                  onClick={() => close(entry.id)}>×</button>
              ) : null}
            </div>
          ))}
        </div>,
        document.body,
      ) : null}
    </ToastContext.Provider>
  )
}

export function useToast(): ToastValue {
  const ctx = useContext(ToastContext)
  if (!ctx) throw new Error('useToast must be used inside <ToastProvider>')
  return ctx
}
