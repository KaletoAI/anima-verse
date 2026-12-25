import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { useI18n } from './i18n/I18nProvider'
import { TABS, isTabId, type TabId } from './tabs/registry'
import { ErrorBoundary } from './components/ErrorBoundary'
import { CharacterFormHostProvider } from './help/CharacterFormHostProvider'
import { GenerationIndicator } from './components/GenerationIndicator'
import { FreezeToggle } from './components/FreezeToggle'
import { SleepToggle } from './components/SleepToggle'
import { ServerMenu } from './components/ServerMenu'
import { GameClock } from './components/GameClock'
import { useAuth } from './lib/AuthGate'
import { hasUnsavedWork } from './lib/unsavedGuard'
import { useIsVariant } from './lib/variant'
import { HelpProvider } from './help/HelpContext'
import { HelpPanel } from './help/HelpPanel'
import { TranslatePanel } from './help/TranslatePanel'
import { PromptHelpPanel } from './help/PromptHelpPanel'
import { SidePanelDock } from './help/SidePanelDock'

function readHashTab(): TabId {
  const raw = window.location.hash.replace(/^#\/?/, '').toLowerCase()
  return isTabId(raw) ? raw : 'characters'
}

// The UI languages there are (only de.json exists; English is the source).
const UI_LANGS = [
  { v: 'de', l: 'Deutsch' },
  { v: 'en', l: 'English' },
]

export default function App() {
  const { t, lang, setLang } = useI18n()
  const { user, logout } = useAuth()
  // The current language is always offered (e.g. the browser default 'fr').
  const langOpts = UI_LANGS.some((o) => o.v === lang) ? UI_LANGS : [{ v: lang, l: lang }, ...UI_LANGS]
  const [active, setActive] = useState<TabId>(readHashTab)
  // The tab a guard is currently holding back — null while nothing is pending.
  // A tab switch unmounts the tab, so a tab with an unsaved local draft (the
  // map editor's batch save) would lose it without a word; `hasUnsavedWork`
  // is any registered editor's answer to "may I go?".
  const [leaveTo, setLeaveTo] = useState<TabId | null>(null)
  const activeRef = useRef<TabId>(active)
  activeRef.current = active
  // Set while we put the hash back ourselves, so the correction does not read
  // as a second navigation attempt.
  const revertingRef = useRef(false)

  const go = useCallback((id: TabId) => {
    window.location.hash = `#/${id}`
    setActive(id)
  }, [])

  useEffect(() => {
    const onHashChange = () => {
      if (revertingRef.current) { revertingRef.current = false; return }
      const next = readHashTab()
      if (next === activeRef.current) return
      // Browser back/forward is a tab switch like any other and must ask the
      // same question — the hash goes back until the answer is in.
      if (hasUnsavedWork()) {
        revertingRef.current = true
        window.location.hash = `#/${activeRef.current}`
        setLeaveTo(next)
        return
      }
      setActive(next)
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  const select = useCallback((id: TabId) => {
    if (id !== activeRef.current && hasUnsavedWork()) { setLeaveTo(id); return }
    go(id)
  }, [go])

  const isVariant = useIsVariant()
  const tabs = TABS.filter((tab) => !tab.variantOnly || isVariant)
  const ActiveComponent = tabs.find((tab) => tab.id === active)?.Component
  // A link to a tab this world does not have opens what an unknown one opens.
  useEffect(() => { if (isVariant === false && !ActiveComponent) go('characters') }, [isVariant, ActiveComponent, go])

  return (
    <HelpProvider>
    <CharacterFormHostProvider>
    <div className="ga-shell">
      <header className="ga-header">
        <h1>{t('Game Admin')}</h1>
        <div className="ga-header-controls" style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10 }}>
          <GameClock />
          <FreezeToggle />
          <SleepToggle />
          <GenerationIndicator />
          <ServerMenu />
          <select
            className="ga-input"
            style={{ width: 'auto', padding: '3px 8px', fontSize: '0.85em' }}
            value={lang}
            onChange={(e) => setLang(e.target.value)}
            title={t('Language')}
            aria-label={t('Language')}
          >
            {langOpts.map((o) => (
              <option key={o.v} value={o.v}>
                {o.l}
              </option>
            ))}
          </select>
          {user ? <span style={{ opacity: 0.7, fontSize: '0.85em' }}>{user.username}</span> : null}
          <button className="ga-btn ga-btn-sm" onClick={() => { void logout() }}>{t('Logout')}</button>
        </div>
      </header>
      <nav className="ga-tabs" role="tablist">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            role="tab"
            aria-selected={active === tab.id}
            className={`ga-tab${active === tab.id ? ' is-active' : ''}`}
            onClick={() => select(tab.id)}
          >
            {t(tab.label)}
          </button>
        ))}
      </nav>
      <main className="ga-body">
        {ActiveComponent ? (
          <ErrorBoundary key={active}>
            <Suspense fallback={<div className="ga-placeholder">{t('Loading…')}</div>}>
              <ActiveComponent />
            </Suspense>
          </ErrorBoundary>
        ) : (
          <div className="ga-placeholder">{isVariant === null ? t('Loading…') : t('Unknown tab')}</div>
        )}
      </main>
      {leaveTo ? (
        <div className="ga-modal-backdrop" role="presentation">
          <div className="ga-modal" role="dialog" aria-modal="true"
            aria-label={t('Unsaved changes')} style={{ maxWidth: 460 }}>
            <div className="ga-modal-header">
              <h3>{t('Unsaved changes')}</h3>
            </div>
            <div className="ga-modal-body">
              {t('This tab holds changes that were never saved. Leaving it discards them.')}
            </div>
            <div className="ga-modal-footer">
              <button className="ga-btn" onClick={() => setLeaveTo(null)}>
                {t('Stay')}
              </button>
              <button className="ga-btn ga-btn-danger"
                onClick={() => { const id = leaveTo; setLeaveTo(null); go(id) }}>
                {t('Leave and discard')}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      <HelpPanel />
      <TranslatePanel />
      <PromptHelpPanel />
      <SidePanelDock />
    </div>
    </CharacterFormHostProvider>
    </HelpProvider>
  )
}
