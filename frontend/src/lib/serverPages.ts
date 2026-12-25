/** The address of a section of the server's own settings page: its hash names the section, `section/page`, or one of the
 *  pages it shows inside itself (`_models`; the list stands in static/admin/settings.js). */
export function settingsUrl(section: string): string {
  return section ? `/admin/settings#${section}` : '/admin/settings'
}

/** Where the chain of backends of every occasion stands, and the backends themselves. */
export const ROUTING_SECTION = 'image_generation/routing'
export const BACKENDS_SECTION = 'image_generation/backends'

/** The server pages the header offers; the sidebar there leads to the rest. */
export const SERVER_PAGES: ReadonlyArray<{ section: string; label: string }> = [
  { section: '', label: 'Settings' },
  { section: '_models', label: 'Model capabilities' },
  { section: '_templates', label: 'LLM templates' },
  { section: '_agent_loop', label: 'Agent loop' },
  { section: '_users', label: 'User management' },
  { section: '_llm_log', label: 'Logs' },
  { section: '_dashboard', label: 'Dashboard' },
]
