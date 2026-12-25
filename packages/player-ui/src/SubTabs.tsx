import type { KeyboardEvent, ReactNode } from 'react'

export interface SubTab<T extends string> {
  id: T
  label: ReactNode
  title?: string
  /** The tab cannot be opened now; its `title` says why. */
  disabled?: boolean
}

/**
 * The one bar of sub-tabs, in a neutral look: green belongs to the main action of a screen (Save, Build), never to the
 * tab that happens to be open.
 *
 *   <SubTabs tabs={[{ id: 'a', label: t('A') }]} value={tab} onChange={setTab} label={t('Quests')} />
 *
 * `onChange` is a request: a caller that holds unsaved work asks first (`guard(() => setTab(id))`) and the bar keeps
 * showing `value`. So the arrow keys only move the focus, Enter or Space opens. `inline` is the bar inside a panel or
 * a toolbar, without its own line and margin. `panel` is the id of the element the tabs switch, `idPrefix` gives the
 * tabs ids. To remember the tab: `useStoredSubTab` (frontend/src/lib).
 */
export function SubTabs<T extends string>({ tabs, value, onChange, label, inline, panel, idPrefix }: {
  tabs: ReadonlyArray<SubTab<T>>
  value: T
  onChange: (id: T) => void
  label?: string
  inline?: boolean
  panel?: string
  idPrefix?: string
}) {
  const move = (event: KeyboardEvent<HTMLElement>) => {
    const buttons = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]:not(:disabled)')]
    const at = buttons.indexOf(document.activeElement as HTMLElement)
    const next = event.key === 'ArrowRight' ? at + 1 : event.key === 'ArrowLeft' ? at - 1
      : event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : null
    if (next === null || at < 0) return
    event.preventDefault()
    buttons[(next + buttons.length) % buttons.length].focus()
  }
  const known = tabs.some((tab) => tab.id === value)
  return (
    <nav className={`ga-subtabs${inline ? ' ga-subtabs-inline' : ''}`} role="tablist" aria-label={label} onKeyDown={move}>
      {tabs.map((tab, i) => (
        <button key={tab.id} type="button" role="tab" id={idPrefix ? idPrefix + tab.id : undefined} data-tab={tab.id}
          aria-selected={tab.id === value} aria-controls={panel} tabIndex={tab.id === value || (!known && i === 0) ? 0 : -1}
          className={`ga-subtab${tab.id === value ? ' is-active' : ''}`} title={tab.title} disabled={tab.disabled}
          onClick={() => { if (tab.id !== value) onChange(tab.id) }}>
          {tab.label}
        </button>
      ))}
    </nav>
  )
}
