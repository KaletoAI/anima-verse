import { useI18n } from '../i18n/I18nProvider'

/** Shown after a save refused as stale (`lib/stale`): the draft stays until the admin reloads. */
export function StaleNotice({ message, onReload }: { message: string; onReload: () => void }) {
  const { t } = useI18n()
  return (
    <div className="ga-hint ga-stale-notice" role="alert">
      <span>{message}</span>
      <button type="button" className="ga-btn ga-btn-sm" onClick={onReload}>{t('Reload')}</button>
    </div>
  )
}
