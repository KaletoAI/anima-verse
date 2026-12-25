import { useCallback, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'

export interface ConfirmRequest {
  title: string
  /** What goes and what stays, already translated. */
  message: string
  /** The verb of the action; "Delete" without one. */
  confirmLabel?: string
  run: () => unknown
}

/**
 * The question before a final delete (or any other step that cannot be taken back):
 *
 *   const { ask, dialog } = useConfirm()
 *   <button onClick={() => ask({ title: t('Delete event'), message: …, run: () => remove(id) })}>…</button>
 *   {dialog}
 *
 * `run` starts only after the confirmation and reports its own failure.
 */
export function useConfirm() {
  const { t } = useI18n()
  const [request, setRequest] = useState<ConfirmRequest | null>(null)
  const ask = useCallback((next: ConfirmRequest) => setRequest(next), [])
  const dialog = (
    <ConfirmDialog open={request !== null} title={request?.title || ''} message={request?.message || ''}
      confirmLabel={request?.confirmLabel || t('Delete')} danger
      onConfirm={() => { const run = request?.run; setRequest(null); void run?.() }}
      onClose={() => setRequest(null)} />
  )
  return { ask, dialog }
}
