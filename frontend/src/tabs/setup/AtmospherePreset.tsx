import { useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { GROUPS, type Catalog, type Obj } from './atmosphereMath'

/** The preset of the world or of a zone. A preset is a starting point: choosing one drops the own values,
 *  after a confirmation when there are any. Only a zone has "inherit" and stores `default` by name. */
export function AtmospherePreset({ cat, own, zone = false, onChoose }: {
  cat: Catalog
  own: Obj
  zone?: boolean
  /** The preset and nothing else: what is stored from now on. */
  onChoose: (next: Obj) => void
}) {
  const { t } = useI18n()
  const [pending, setPending] = useState<string | null>(null)
  const none = zone ? '' : 'default'
  const stored = (preset: string): Obj => (preset === none ? {} : { preset })
  const ownGroups = GROUPS.filter(g => g in own)
  return <>
    <ConfirmDialog open={pending !== null} title={t('Start over from the preset?')}
      message={t('A preset is a starting point: choosing it drops the own values of {groups}.').replace('{groups}', ownGroups.join(', '))}
      confirmLabel={t('Start over')} danger
      onConfirm={() => { onChoose(stored(pending!)); setPending(null) }}
      onClose={() => setPending(null)} />
    <label className="ga-atm-field"><span>{t('Preset')}</span>
      <select className="ga-input" value={typeof own.preset === 'string' ? own.preset : none} onChange={e => {
        if (ownGroups.length) setPending(e.target.value)
        else onChoose(stored(e.target.value))
      }}>
        {typeof own.preset === 'string' && !(own.preset in cat.presets)
          && <option value={own.preset}>{own.preset} ({t('unknown')})</option>}
        {zone && <option value="">{t('inherit from the world')}</option>}
        {Object.keys(cat.presets).map(p => <option key={p} value={p}>
          {zone && p === 'default' ? t("default (today's look, inherits nothing)") : p}</option>)}
      </select>
    </label>
  </>
}
