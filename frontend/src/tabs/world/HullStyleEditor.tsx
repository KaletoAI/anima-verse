import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiPut } from '../../lib/api'
import { useConfirm } from '../../lib/useConfirm'
import { useDiscardGuard } from '../../lib/useDraft'

export interface HullStyle {
  id: string
  name: string
  description: string
  door_style?: string
  interior_door_style?: string
  shop_door_style?: string
  origin: string
  palette: { frame: string; shop: string; awning: string; [key: string]: unknown }
  roof: { max_rise_m: number; max_rise_ratio: number; [key: string]: unknown }
  [key: string]: unknown
}

export function HullStyleEditor({ style, onClose, onSaved }: {
  style: HullStyle
  onClose: () => void
  onSaved: () => Promise<void>
}) {
  const { t } = useI18n()
  const [initial] = useState(() => {
    const doc: Record<string, unknown> = { ...style }
    delete doc.id
    delete doc.origin
    return JSON.stringify(doc, null, 2)
  })
  const [text, setText] = useState(initial)
  const [id, setId] = useState(style.id)
  const dirty = text !== initial || id !== style.id
  const { guard, dialog: discardDialog } = useDiscardGuard(dirty)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    dialog.current?.focus()
    return () => previous?.focus()
  }, [])

  const { ask, dialog: confirmDialog } = useConfirm()
  const leave = () => { if (!busy) guard(onClose) }

  const save = async (reset: boolean) => {
    setBusy(true)
    setError('')
    try {
      const path = `/world/hull-styles/${encodeURIComponent(reset ? style.id : id.trim())}`
      if (reset) await apiDelete(path)
      else {
        const doc: unknown = JSON.parse(text)
        if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
          setError(t('Style JSON must be an object.'))
          return
        }
        await apiPut(path, doc)
      }
      await onSaved()
      onClose()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return createPortal(<>
    <div className="ga-modal-backdrop" onMouseDown={leave}>
      <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('Edit hull style')}
        tabIndex={-1} ref={dialog} style={{ maxWidth: 760 }}
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === 'Escape') leave()
          if (e.key === 'Tab') {
            const controls = dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input, textarea')
            if (!controls?.length) return
            const first = controls[0], last = controls[controls.length - 1]
            if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) {
              e.preventDefault(); last.focus()
            } else if (!e.shiftKey && document.activeElement === last) {
              e.preventDefault(); first.focus()
            }
          }
        }}>
        <div className="ga-modal-header">
          <h3>{t('Edit hull style')}: {style.name}</h3>
          <button className="ga-modal-close" disabled={busy} onClick={leave} aria-label={t('Close')}>×</button>
        </div>
        <div className="ga-modal-body ga-form">
          <label>{t('Style id')}
            <input className="ga-input" value={id} disabled={busy} style={{ maxWidth: 260 }} onChange={(e) => setId(e.target.value)} />
            <span className="ga-hint">{t('Save stores it for this world; another id makes a new style.')}</span>
          </label>
          <label>{t('Style JSON')}
            <textarea className="ga-input" rows={22} value={text} disabled={busy}
              spellCheck={false} style={{ width: '100%', fontFamily: 'monospace' }}
              onChange={(e) => setText(e.target.value)} />
          </label>
          {error ? <div role="alert">{error}</div> : null}
        </div>
        <div className="ga-modal-footer" style={{ display: 'flex', gap: 8 }}>
          <DetailToolbar inline dirty={dirty} saving={busy} onSave={() => { void save(false) }}
            onDiscard={() => { setText(initial); setId(style.id); setError('') }} onCancel={onClose}
            extra={style.origin === 'world' ? <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
            onClick={() => ask({ title: t('Reset to shipped'), confirmLabel: t('Reset to shipped'), run: () => save(true),
              message: t('The version of “{name}” of this world is deleted; the shipped one applies again.').replace('{name}', style.name) })}>{t('Reset to shipped')}</button> : null} />
        </div>
      </div>
    </div>
    {confirmDialog}
    {discardDialog}
  </>, document.body,
  )
}
