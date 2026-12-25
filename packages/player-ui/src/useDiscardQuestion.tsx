import { useCallback, useEffect, useRef, useState } from 'react'
import { useI18n } from './I18nProvider'
import { ConfirmDialog } from './character/ConfirmDialog'

/**
 * The one question before typed work is lost.
 *
 *   const { guard, dialog } = useDiscardQuestion(() => prompt !== opened)
 *   <><Modal … onClose={() => guard(onClose)}>…</Modal>{dialog}</>
 *
 * `guard(fn)` runs `fn` at once while nothing is unsaved, otherwise after the user confirmed. The question goes when there
 * is nothing left to lose: saved meanwhile, or the dialog that asked was closed.
 *
 * An editor of Game-Admin takes `useDiscardGuard` (frontend/src/lib/useDraft), which also asks on a tab switch and a
 * reload of the page.
 */
export function useDiscardQuestion(unsaved: () => boolean) {
  const { t } = useI18n()
  const [pending, setPending] = useState<(() => void) | null>(null)
  const live = useRef(unsaved)
  live.current = unsaved
  const guard = useCallback((fn: () => void) => {
    if (live.current()) setPending(() => fn)
    else fn()
  }, [])
  // After every render, so without a list: only the caller knows when what is unsaved has changed.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (pending && !live.current()) setPending(null) })
  const dialog = (
    <ConfirmDialog open={pending !== null} title={t('Discard unsaved changes?')}
      message={t('The open entry has changes that were never saved. Continuing discards them.')}
      confirmLabel={t('Discard')} danger
      onConfirm={() => { const fn = pending; setPending(null); fn?.() }}
      onClose={() => setPending(null)} />
  )
  return { guard, dialog, asking: pending !== null }
}
