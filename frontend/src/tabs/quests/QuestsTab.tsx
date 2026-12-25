import { SubTabs } from '@anima/player-ui'
import { useCallback, useRef } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { useStoredSubTab } from '../../lib/useStoredSubTab'
import { RunsView } from './RunsView'
import { StoriesView } from './StoriesView'
import { TemplatesView } from './TemplatesView'
import type { PaneGuard } from './TemplatesView'

type SubTab = 'runs' | 'templates' | 'stories'

/** The sub-tabs that exist, in their order. */
const SUBTABS: { id: SubTab; label: string }[] = [
  { id: 'runs', label: 'Runs' },
  { id: 'templates', label: 'Templates' },
  { id: 'stories', label: 'Stories' },
]

/**
 * The Quests tab: sub-tabs over the quest panes, exactly one pane mounted at a time (each owns its draft and its
 * discard guard). A sub-tab switch asks the open pane's guard first, so a dirty template is not dropped silently.
 */
export function QuestsTab() {
  const { t } = useI18n()
  const [subtab, setSubtab] = useStoredSubTab<SubTab>('ga-quests-subtab', 'runs', SUBTABS.map((s) => s.id))
  const paneGuard = useRef<PaneGuard | null>(null)
  const onGuard = useCallback((guard: PaneGuard | null) => { paneGuard.current = guard }, [])

  const select = (id: SubTab) => {
    if (id === subtab) return
    if (paneGuard.current) paneGuard.current(() => setSubtab(id))
    else setSubtab(id)
  }

  return (
    <>
      <SubTabs label={t('Quests')} value={subtab} onChange={select}
        tabs={SUBTABS.map((s) => ({ id: s.id, label: t(s.label) }))} />
      {subtab === 'runs' ? <RunsView /> : null}
      {subtab === 'templates' ? <TemplatesView onGuard={onGuard} onStarted={() => select('runs')} /> : null}
      {subtab === 'stories' ? <StoriesView onGuard={onGuard} /> : null}
    </>
  )
}
