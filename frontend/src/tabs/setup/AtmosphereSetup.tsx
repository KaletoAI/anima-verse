import { useCallback, useEffect, useMemo, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { WorldLightsPanel } from '../world/LightEditors'
import { AtmosphereFields } from './AtmosphereFields'
import { AtmospherePreset } from './AtmospherePreset'
import { AtmosphereZones } from './AtmosphereZones'
import { BackdropSetup } from './BackdropSetup'
import { dropValue, isObj, putValue, refusedZones, resolveWorld, worldOrigins, type Catalog, type Obj } from './atmosphereMath'
import { ENABLED_PATH, refusedBackdrop, SECTIONS_PATH, storeBackdrop, type Backdrop } from './backdropMath'
import { deleteAt, getAt, setAt, type Json } from './schemaValues'

const PATH = 'atmosphere.settings'
const ZONES_PATH = 'atmosphere.zones'
/** The sub-tab last used, remembered like the one of Setup itself. */
const TAB_KEY = 'ga-atmosphere-subtab'
const TABS = ['world', 'zones', 'backdrop'] as const
type Tab = typeof TABS[number]

/**
 * Setup → Atmosphere, three sub-tabs: the world's look (app/core/atmosphere.py, contract § A17b), its zones
 * (§ A17d) and the far backdrop (app/core/backdrop.py, § A17), whose settings live in the group `game`. A tab once opened stays mounted, so unsaved lamps, opened zones and the map keep their state. Every
 * field shows its EFFECTIVE value; an edit stores only an own value. Saved with Save at the top; the server
 * checks the same limits as the World Dev tools set_atmosphere and set_atmosphere_zone.
 */
export function AtmosphereSetup({ values, loaded, refusal, onChange, onReset }: {
  values: Json
  /** The values as they are stored. */
  loaded: Json
  /** Why the server refused the last save, '' when it did not. */
  refusal: string
  onChange: (path: string, next: Json) => void
  onReset: (path: string) => void
}) {
  const { t } = useI18n()
  const [cat, setCat] = useState<Catalog | null>(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<Tab>(() => {
    try { return TABS.find(id => id === localStorage.getItem(TAB_KEY)) ?? 'world' } catch { return 'world' }
  })
  const [visited, setVisited] = useState<ReadonlySet<Tab>>(() => new Set([tab]))
  useEffect(() => {
    let live = true
    apiGet<Catalog>('/admin/world-settings/atmosphere')
      .then(data => { if (live) setCat(data) })
      .catch(e => { if (live) setError(String(e)) })
    return () => { live = false }
  }, [])
  const own = useMemo<Obj>(() => { const v = getAt(values, PATH); return isObj(v) ? v : {} }, [values])
  const zones = useMemo<Json[]>(() => { const v = getAt(values, ZONES_PATH); return Array.isArray(v) ? v : [] }, [values])
  const show = useCallback((next: Tab) => {
    setTab(next)
    setVisited(old => new Set(old).add(next))
    try { localStorage.setItem(TAB_KEY, next) } catch { /* Storage can be disabled. */ }
  }, [])
  // A refused save that names a zone leads to it; one about the world leaves the tab alone.
  const zoneRefused = cat !== null && refusedZones(cat, refusal, zones.map(zone => (isObj(zone) ? zone : {}))).at.length > 0
  const backdropRefused = refusedBackdrop(refusal) !== null
  useEffect(() => {
    if (zoneRefused) show('zones')
    else if (backdropRefused) show('backdrop')
  }, [zoneRefused, backdropRefused, refusal, show])
  if (error) return <div role="alert">{t('Failed to load')}: {error}</div>
  if (!cat) return <div>{t('Loading…')}</div>
  const storeZones = (next: Json[]) => {
    const before = getAt(loaded, ZONES_PATH)
    if (next.length) onChange(ZONES_PATH, setAt(values, ZONES_PATH, next))
    // No zone left is the shipped default: said as a reset, the save does not ask about a dropped setting.
    else if (Array.isArray(before) && before.length) onReset(ZONES_PATH)
    // None was stored either: back to what was loaded, nothing to save.
    else onChange(ZONES_PATH, before === undefined ? deleteAt(values, ZONES_PATH) : setAt(values, ZONES_PATH, before))
  }
  const storeSections = (next: Backdrop) => {
    const got = storeBackdrop(cat.backdrop, values, loaded, next)
    onChange(ENABLED_PATH, got.values)
    if (got.clear) onReset(SECTIONS_PATH)
    else onChange(SECTIONS_PATH, got.values)
  }
  const store = (next: Obj) => onChange(PATH, setAt(values, PATH, next))
  const tabs: Array<[Tab, string]> = [['world', t('World')], ['zones', `${t('Zones')} (${zones.length})`], ['backdrop', t('Backdrop')]]
  return <>
    <nav className="ga-subtabs" aria-label={t('Atmosphere')}>
      {tabs.map(([id, label]) => <button type="button" key={id} aria-pressed={tab === id}
        className={`ga-btn ga-btn-sm${tab === id ? ' ga-btn-primary' : ''}`} onClick={() => show(id)}>{label}</button>)}
    </nav>
    {visited.has('world') && <div hidden={tab !== 'world'}><div className="ga-form">
      <p className="ga-hint">{t('How the 3D world looks — pure optics: the game clock, schedules and prompts keep the real time. Changes are saved with Save at the top.')}</p>
      <p className="ga-hint">{t('Preview: the native client shows a saved change with its next world poll (about 3 seconds). Offline before/after pictures: dump the world with native/tools/dump_payloads.py and run the client with --offline=DIR --shot=OUT (sets -no-atmosphere and -no-bloom for comparison; with weather also -no-rain and -dry).')}</p>
      <div className="ga-atm-grid">
        <AtmospherePreset cat={cat} own={own} onChoose={store} />
        {Object.keys(own).length > 0 && <div className="ga-atm-field"><span>&nbsp;</span>
          <button type="button" className="ga-btn ga-btn-sm" onClick={() => store({})}>{t("Today's look (clear all)")}</button></div>}
      </div>
      <AtmosphereFields cat={cat} values={resolveWorld(cat, own)} own={own} origin={worldOrigins(own)}
        put={(path, value) => store(value === undefined
          ? dropValue(own, path, next => resolveWorld(cat, next)) : putValue(own, path, value))}>
        <WorldLightsPanel />
      </AtmosphereFields>
    </div></div>}
    {visited.has('zones') && <div hidden={tab !== 'zones'}><div className="ga-form">
      <AtmosphereZones cat={cat} world={own} stored={zones} refusal={refusal} visible={tab === 'zones'}
        onChange={storeZones} />
    </div></div>}
    {visited.has('backdrop') && <div hidden={tab !== 'backdrop'}><div className="ga-form">
      <BackdropSetup cat={cat.backdrop} values={values} refusal={refusal} visible={tab === 'backdrop'} onChange={storeSections} />
    </div></div>}
  </>
}
