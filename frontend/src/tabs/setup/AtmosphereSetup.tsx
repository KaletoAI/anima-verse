import { useEffect, useMemo, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { WorldLightsPanel } from '../world/LightEditors'
import { AtmosphereFields } from './AtmosphereFields'
import { AtmospherePreset } from './AtmospherePreset'
import { AtmosphereZones } from './AtmosphereZones'
import { isObj, putValue, resolveWorld, worldOrigins, type Catalog, type Obj } from './atmosphereMath'
import { getAt, setAt, type Json } from './schemaValues'

const PATH = 'atmosphere.settings'
const ZONES_PATH = 'atmosphere.zones'

/**
 * Setup → Atmosphere: the world's look (app/core/atmosphere.py, contract § A17b) and its zones (§ A17d). Every
 * field shows its EFFECTIVE value; an edit stores only an own value. Saved with Save at the top; the server
 * checks the same limits as the World Dev tools set_atmosphere and set_atmosphere_zone.
 */
export function AtmosphereSetup({ values, refusal, onChange, onReset }: {
  values: Json
  /** Why the server refused the last save, '' when it did not. */
  refusal: string
  onChange: (path: string, next: Json) => void
  onReset: (path: string) => void
}) {
  const { t } = useI18n()
  const [cat, setCat] = useState<Catalog | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    apiGet<Catalog>('/admin/world-settings/atmosphere')
      .then(data => { if (live) setCat(data) })
      .catch(e => { if (live) setError(String(e)) })
    return () => { live = false }
  }, [])
  const own = useMemo<Obj>(() => { const v = getAt(values, PATH); return isObj(v) ? v : {} }, [values])
  const zones = useMemo<Json[]>(() => { const v = getAt(values, ZONES_PATH); return Array.isArray(v) ? v : [] }, [values])
  if (error) return <div role="alert">{t('Failed to load')}: {error}</div>
  if (!cat) return <div>{t('Loading…')}</div>
  const store = (next: Obj) => onChange(PATH, setAt(values, PATH, next))
  return <div className="ga-form">
    <p className="ga-hint">{t('How the 3D world looks — pure optics: the game clock, schedules and prompts keep the real time. Changes are saved with Save at the top.')}</p>
    <p className="ga-hint">{t('Preview: the native client shows a saved change with its next world poll (about 3 seconds). Offline before/after pictures: dump the world with native/tools/dump_payloads.py and run the client with --offline=DIR --shot=OUT (sets -no-atmosphere and -no-bloom for comparison; with weather also -no-rain and -dry).')}</p>
    <div className="ga-atm-grid">
      <AtmospherePreset cat={cat} own={own} onChoose={store} />
      {Object.keys(own).length > 0 && <div className="ga-atm-field"><span>&nbsp;</span>
        <button type="button" className="ga-btn ga-btn-sm" onClick={() => store({})}>{t("Today's look (clear all)")}</button></div>}
    </div>
    <AtmosphereFields cat={cat} values={resolveWorld(cat, own)} own={own} origin={worldOrigins(own)}
      put={(path, value) => store(putValue(own, path, value))}>
      <WorldLightsPanel />
    </AtmosphereFields>
    <AtmosphereZones cat={cat} world={own} stored={zones} refusal={refusal}
      // No zone left is the shipped default: said as a reset, the save does not ask about a dropped setting.
      onChange={next => (next.length ? onChange(ZONES_PATH, setAt(values, ZONES_PATH, next)) : onReset(ZONES_PATH))} />
  </div>
}
