import type { ReactNode } from 'react'
import { settingsUrl } from '../lib/serverPages'

/** A link into the server's settings, instead of a path as text. It opens beside the page, so an open form stays. */
export function SettingsLink({ section, children }: { section: string; children: ReactNode }) {
  return <a className="ga-settings-link" href={settingsUrl(section)} target="_blank" rel="noreferrer">{children}</a>
}
