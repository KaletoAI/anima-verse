import { useI18n } from '../../i18n/I18nProvider'

/** Shown after a refused save (`usePlaceRevision`): the draft stays until the admin reloads. */
export function StalePlaceNotice({ stale, onReload }: { stale: boolean; onReload: () => void }) {
  const { t } = useI18n()
  if (!stale) return null
  return (
    <div className="ga-hint ga-stale-place" role="alert">
      <span>{t('This place was changed elsewhere since you opened it. Reload it to continue; your edits here are lost.')}</span>
      <button type="button" className="ga-btn ga-btn-sm" onClick={onReload}>{t('Reload')}</button>
    </div>
  )
}
