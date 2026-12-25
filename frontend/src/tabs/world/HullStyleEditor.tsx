import { useState } from 'react'
import { Modal } from '@anima/player-ui'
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
  const { ask, dialog: confirmDialog } = useConfirm()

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

  return (
    <>
      <Modal title={`${t('Edit hull style')}: ${style.name}`} label={t('Edit hull style')} busy={busy}
        onClose={() => guard(onClose)} style={{ maxWidth: 760 }} bodyClassName="ga-form"
        footer={
          <>
            <DetailToolbar inline dirty={dirty} saving={busy} onSave={() => { void save(false) }}
              onDiscard={() => { setText(initial); setId(style.id); setError('') }} onCancel={onClose}
              extra={style.origin === 'world' ? <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
              onClick={() => ask({ title: t('Reset to shipped'), confirmLabel: t('Reset to shipped'), run: () => save(true),
                message: t('The version of “{name}” of this world is deleted; the shipped one applies again.').replace('{name}', style.name) })}>{t('Reset to shipped')}</button> : null} />
          </>
        }>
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
      </Modal>
      {confirmDialog}
      {discardDialog}
    </>
  )
}
