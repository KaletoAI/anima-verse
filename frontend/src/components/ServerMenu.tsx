import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../i18n/I18nProvider'
import { SERVER_PAGES, settingsUrl } from '../lib/serverPages'

/** Header menu "Server": the way to the pages the server renders itself. They open in this window; "Back to Game-Admin"
 *  at the top of their sidebar leads back, and unsaved work here asks before it is left. */
export function ServerMenu() {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement | null>(null)
  const button = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: Event) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); button.current?.focus() } }
    document.addEventListener('mousedown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('mousedown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [open])
  return (
    <div ref={root} className="ga-server-menu">
      <button ref={button} type="button" className="ga-btn ga-btn-sm" aria-expanded={open} onClick={() => setOpen(!open)}
        title={t('Settings, models, logs and the other pages of the server')}>
        {t('Server')} ▾
      </button>
      {open ? (
        <nav aria-label={t('Server')}>
          {SERVER_PAGES.map((page) => <a key={page.section} href={settingsUrl(page.section)}>{t(page.label)}</a>)}
        </nav>
      ) : null}
    </div>
  )
}
