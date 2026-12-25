/**
 * Game-Admin "Improvements" tab — the idle-time worker's queue.
 *
 * Two views over the same data: the QUEUE is what will run next and whether
 * the engine may run it at all; the ENTRIES are the standing orders that
 * produce those steps. The queue is the default because it answers the
 * question the tab is opened with: is anything happening.
 */
import { SubTabs } from '@anima/player-ui'
import { useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { UnsavedScopeProvider } from '../../lib/UnsavedScopeProvider'
import { useUnsavedScope } from '../../lib/useDraft'
import { QueueView } from './QueueView'
import { EntriesView } from './EntriesView'

type View = 'queue' | 'entries'

export function ImprovementsTab() {
  const { t } = useI18n()
  const [view, setView] = useState<View>('queue')
  const { scope, guard, dialog } = useUnsavedScope()

  return (
    <>
      <SubTabs value={view} onChange={(next) => guard(() => setView(next))}
        tabs={[{ id: 'queue', label: t('Queue') }, { id: 'entries', label: t('Entries') }]} />
      <UnsavedScopeProvider scope={scope}>
        {view === 'queue' ? <QueueView /> : <EntriesView />}
      </UnsavedScopeProvider>
      {dialog}
    </>
  )
}
