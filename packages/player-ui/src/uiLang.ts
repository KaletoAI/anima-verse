/**
 * The language of the page: `?lang=` overrides, otherwise localStorage('uiLang'), otherwise the browser language (like the legacy
 * main UI: `navigator.language || 'de'`), never hard 'en'.
 */
export function uiLang(): string {
  if (typeof window === 'undefined') return 'en'
  const fromUrl = new URL(window.location.href).searchParams.get('lang')
  if (fromUrl) return fromUrl
  const fromStorage = window.localStorage.getItem('uiLang')
  if (fromStorage) return fromStorage
  return (window.navigator.language || 'de').split('-')[0] || 'de'
}
