import { useEffect, useMemo, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { getAt, setAt, type Json } from './schemaValues'
import { WorldLightsPanel } from '../world/LightEditors'

type Obj = { [key: string]: Json }
type Catalog = { defaults: Obj; presets: Record<string, Obj>; limits: Record<string, [number, number]>; tonemappers: string[] }

const PATH = 'atmosphere.settings'
const GROUPS = ['visual_hour', 'daylight_max', 'sky', 'ambient', 'fog', 'bloom', 'tonemap', 'light_budget', 'weather'] as const
/** atmosphere.WEATHER_MODES (Paket 4). */
const WEATHER_MODES = ['off', 'fixed', 'season'] as const
/** atmosphere.LIGHT_BUDGET: real lamps at once (Paket 3, contract § A17b). */
const LIGHT_BUDGET: [number, number] = [6, 32]

const isObj = (v: Json | undefined): v is Obj => v !== null && typeof v === 'object' && !Array.isArray(v)

/** atmosphere.py _overlay: a dict laid over a dict merges, anything else replaces. */
function overlay(base: Json | undefined, top: Json): Json {
  if (isObj(base) && isObj(top)) {
    const out: Obj = { ...base }
    for (const [k, v] of Object.entries(top)) out[k] = overlay(base[k], v)
    return out
  }
  return structuredClone(top)
}

/** atmosphere.py resolve: defaults, then the preset, then the world's own values. */
function resolve(cat: Catalog, own: Obj): Obj {
  const preset = typeof own.preset === 'string' && cat.presets[own.preset] ? own.preset : 'default'
  let out = overlay(cat.defaults, cat.presets[preset]) as Obj
  for (const g of GROUPS) if (g in own) out = { ...out, [g]: overlay(out[g], own[g]) }
  return out
}

/**
 * Setup → Atmosphere: the world's look (app/core/atmosphere.py, contract § A17b). Every field shows its
 * EFFECTIVE value (preset or own); an edit stores only the world's own value, "Preset" drops it again.
 * Saved with Save at the top; the server checks the same limits as the World Dev tool set_atmosphere.
 */
export function AtmosphereSetup({ values, onChange }: { values: Json; onChange: (path: string, next: Json) => void }) {
  const { t } = useI18n()
  const [cat, setCat] = useState<Catalog | null>(null)
  const [error, setError] = useState('')
  const [pendingPreset, setPendingPreset] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    apiGet<Catalog>('/admin/world-settings/atmosphere')
      .then(data => { if (live) setCat(data) })
      .catch(e => { if (live) setError(String(e)) })
    return () => { live = false }
  }, [])
  const own = useMemo<Obj>(() => { const v = getAt(values, PATH); return isObj(v) ? v : {} }, [values])
  if (error) return <div role="alert">{t('Failed to load')}: {error}</div>
  if (!cat) return <div>{t('Loading…')}</div>
  const eff = resolve(cat, own)
  const store = (next: Obj) => onChange(PATH, setAt(values, PATH, next))
  /** Set (or with undefined drop) one own value at a dotted path inside a group. */
  const put = (path: string, value: Json | undefined) => {
    const [group, ...rest] = path.split('.')
    const next = structuredClone(own)
    if (!rest.length) {
      if (value === undefined) delete next[group]
      else next[group] = value
    } else {
      let node = (isObj(next[group]) ? next[group] : (next[group] = {})) as Obj
      for (const key of rest.slice(0, -1)) node = (isObj(node[key]) ? node[key] : (node[key] = {})) as Obj
      const leaf = rest[rest.length - 1]
      if (value === undefined) delete node[leaf]
      else node[leaf] = value
      if (!Object.keys(next[group] as Obj).length) delete next[group]
    }
    store(next)
  }
  const at = (path: string) => getAt(eff, path)
  const mine = (path: string) => getAt(own, path) !== undefined
  const lim = (key: string) => cat.limits[key] ?? [0, 1]
  const num = (path: string, limit: string, step = 0.05) => {
    const [lo, hi] = lim(limit)
    return <input type="number" className="ga-input" min={lo} max={hi} step={step} value={Number(at(path) ?? 0)}
      onChange={e => { if (e.target.value !== '') put(path, Number(e.target.value)) }} />
  }
  const colour = (path: string) => <input type="color" value={String(at(path) ?? '#000000')}
    onChange={e => put(path, e.target.value)} />
  const flag = (path: string) => <input type="checkbox" checked={at(path) === true} onChange={e => put(path, e.target.checked)} />
  const row = (label: string, path: string, input: JSX.Element) => <label className="ga-atm-field" key={path}>
    <span>{t(label)} {mine(path)
      ? <button type="button" className="ga-btn ga-btn-xs" title={t('Back to the preset value')} onClick={() => put(path, undefined)}>{t('own')} ×</button>
      : <small className="ga-hint">{t('preset')}</small>}</span>
    {input}
  </label>
  const hour = at('visual_hour')
  const hourMode = Array.isArray(hour) ? 'range' : typeof hour === 'number' ? 'fixed' : 'follow'
  const glow = at('sky.horizon_glow')
  const height = at('fog.height')
  const fogEnd = Number(at('fog.end_m')), fogStart = Number(at('fog.start_m'))
  const presetOf = typeof own.preset === 'string' ? own.preset : 'default'
  const ownGroups = GROUPS.filter(g => g in own)
  const choosePreset = (preset: string) => {
    const next: Obj = preset === 'default' ? {} : { preset }
    if (ownGroups.length) setPendingPreset(preset)
    else store(next)
  }
  const section = (title: string, group: string, body: JSX.Element) => <fieldset className="ga-atm-section" key={group}>
    <legend>{t(title)} {group in own && <button type="button" className="ga-btn ga-btn-xs" onClick={() => put(group, undefined)}>{t('Reset to preset')}</button>}</legend>
    <div className="ga-atm-grid">{body}</div>
  </fieldset>
  return <div className="ga-form">
    <ConfirmDialog open={pendingPreset !== null} title={t('Start over from the preset?')}
      message={t('A preset is a starting point: choosing it drops the own values of {groups}.').replace('{groups}', ownGroups.join(', '))}
      confirmLabel={t('Start over')} danger
      onConfirm={() => { store(pendingPreset === 'default' ? {} : { preset: pendingPreset! }); setPendingPreset(null) }}
      onClose={() => setPendingPreset(null)} />
    <p className="ga-hint">{t('How the 3D world looks — pure optics: the game clock, schedules and prompts keep the real time. Changes are saved with Save at the top.')}</p>
    <p className="ga-hint">{t('Preview: the native client shows a saved change with its next world poll (about 3 seconds). Offline before/after pictures: dump the world with native/tools/dump_payloads.py and run the client with --offline=DIR --shot=OUT (sets -no-atmosphere and -no-bloom for comparison; with weather also -no-rain and -dry).')}</p>
    <div className="ga-atm-grid">
      <label className="ga-atm-field"><span>{t('Preset')}</span>
        <select className="ga-input" value={presetOf} onChange={e => choosePreset(e.target.value)}>
          {Object.keys(cat.presets).map(p => <option key={p} value={p}>{p}</option>)}
        </select>
      </label>
      {Object.keys(own).length > 0 && <div className="ga-atm-field"><span>&nbsp;</span>
        <button type="button" className="ga-btn ga-btn-sm" onClick={() => store({})}>{t("Today's look (clear all)")}</button></div>}
    </div>
    {section('Time and daylight', 'visual_hour', <>
      {row('Visible hour', 'visual_hour', <select className="ga-input" value={hourMode} onChange={e => {
        const m = e.target.value
        put('visual_hour', m === 'follow' ? 'follow' : m === 'fixed' ? 23 : [20, 4])
      }}>
        <option value="follow">{t('follow the clock')}</option>
        <option value="fixed">{t('fixed hour')}</option>
        <option value="range">{t('range (the day drawn as from → to)')}</option>
      </select>)}
      {hourMode === 'fixed' && <label className="ga-atm-field"><span>{t('Hour')}</span>
        <input type="number" className="ga-input" min={0} max={24} step={0.25} value={Number(hour)}
          onChange={e => { if (e.target.value !== '') put('visual_hour', Number(e.target.value)) }} /></label>}
      {hourMode === 'range' && [0, 1].map(i => <label className="ga-atm-field" key={i}><span>{t(i ? 'To' : 'From')}</span>
        <input type="number" className="ga-input" min={0} max={24} step={0.25} value={Number((hour as number[])[i])}
          onChange={e => { if (e.target.value === '') return; const r = [...hour as number[]]; r[i] = Number(e.target.value); put('visual_hour', r) }} /></label>)}
      {row('Daylight max', 'daylight_max', num('daylight_max', 'daylight_max'))}
    </>)}
    {section('Sky', 'sky', <>
      {row('Horizon (day)', 'sky.horizon_day', colour('sky.horizon_day'))}
      {row('Horizon (night)', 'sky.horizon_night', colour('sky.horizon_night'))}
      {(['zenith_day', 'zenith_night'] as const).map(k => row(k === 'zenith_day' ? 'Zenith (day)' : 'Zenith (night)', 'sky.' + k,
        <span>{at('sky.' + k) === null
          ? <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('sky.' + k, String(at('sky.horizon_' + k.slice(7))))}>{t('derived — set')}</button>
          : <>{colour('sky.' + k)} <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('sky.' + k, null)}>{t('derive')}</button></>}</span>))}
      {row('Stars', 'sky.stars', flag('sky.stars'))}
      {row('Moon', 'sky.moon', flag('sky.moon'))}
      {row('Horizon glow', 'sky.horizon_glow', <input type="checkbox" checked={isObj(glow)}
        onChange={e => put('sky.horizon_glow', e.target.checked ? { color: '#ff3d9a', strength: 0.4 } : null)} />)}
      {isObj(glow) && row('Glow colour', 'sky.horizon_glow.color', colour('sky.horizon_glow.color'))}
      {isObj(glow) && row('Glow strength', 'sky.horizon_glow.strength', num('sky.horizon_glow.strength', 'glow_strength'))}
    </>)}
    {section('Ambient light', 'ambient', <>
      {(['day', 'night'] as const).flatMap(part => [
        row(part === 'day' ? 'Day: sky' : 'Night: sky', 'ambient.' + part + '.sky', colour('ambient.' + part + '.sky')),
        row(part === 'day' ? 'Day: ground' : 'Night: ground', 'ambient.' + part + '.ground', colour('ambient.' + part + '.ground')),
        row(part === 'day' ? 'Day: intensity' : 'Night: intensity', 'ambient.' + part + '.intensity', num('ambient.' + part + '.intensity', 'ambient_intensity')),
      ])}
    </>)}
    {section('Fog', 'fog', <>
      {row('Colour', 'fog.color', <span>{at('fog.color') === null
        ? <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('fog.color', '#808080')}>{t('the horizon — set')}</button>
        : <>{colour('fog.color')} <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('fog.color', null)}>{t('horizon')}</button></>}</span>)}
      {row('Start (m)', 'fog.start_m', num('fog.start_m', 'fog_m', 5))}
      {row('End (m)', 'fog.end_m', num('fog.end_m', 'fog_m', 5))}
      {row('Density', 'fog.density', num('fog.density', 'fog_density'))}
      {row('Height fog', 'fog.height', <input type="checkbox" checked={isObj(height)}
        onChange={e => put('fog.height', e.target.checked ? { height_m: 4, falloff_m: 12 } : null)} />)}
      {isObj(height) && row('Fog height (m)', 'fog.height.height_m', num('fog.height.height_m', 'fog_height_m', 1))}
      {isObj(height) && row('Falloff (m)', 'fog.height.falloff_m', num('fog.height.falloff_m', 'fog_falloff_m', 1))}
      {fogStart >= fogEnd && <p role="alert" className="ga-hint">{t('The fog start must lie below its end.')}</p>}
      <p className="ga-hint">{t('Distances count from the point the camera looks at. Inside rooms the outdoor fog does not apply.')}</p>
    </>)}
    {section('Bloom', 'bloom', <>
      {row('Enabled', 'bloom.enabled', flag('bloom.enabled'))}
      {row('Intensity', 'bloom.intensity', num('bloom.intensity', 'bloom_intensity'))}
      {row('Threshold', 'bloom.threshold', num('bloom.threshold', 'bloom_threshold'))}
      {row('Softness', 'bloom.softness', num('bloom.softness', 'bloom_softness'))}
    </>)}
    {section('Lights', 'light_budget', <>
      {row('Light budget', 'light_budget', <span>{at('light_budget') === null || at('light_budget') === undefined
        ? <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('light_budget', 16)}>{t("unset (today's six nearest) — set")}</button>
        : <><input type="number" className="ga-input" min={LIGHT_BUDGET[0]} max={LIGHT_BUDGET[1]} step={1} value={Number(at('light_budget'))}
            onChange={e => { if (e.target.value !== '' && Number.isInteger(e.target.valueAsNumber))
              put('light_budget', Math.min(LIGHT_BUDGET[1], Math.max(LIGHT_BUDGET[0], e.target.valueAsNumber))) }} />
          {' '}<button type="button" className="ga-btn ga-btn-xs" onClick={() => put('light_budget', null)}>{t('unset')}</button></>}</span>)}
      <p className="ga-hint">{t('How many lamps may light at once (6–32), chosen by their effect on the view; the rest keep their halo and a light pool on the ground. Unset = today: the six nearest, no light pools. The player\'s graphics option caps it (low 6, medium 16, high 32).')}</p>
    </>)}
    {section('Weather', 'weather', <>
      {row('Mode', 'weather.mode', <select className="ga-input" value={String(at('weather.mode') ?? 'off')}
        onChange={e => put('weather.mode', e.target.value)}>
        {WEATHER_MODES.map(m => <option key={m} value={m}>{t(m === 'off' ? 'off (no weather)' : m === 'fixed' ? 'fixed (always)' : 'season (where the season says rain)')}</option>)}
      </select>)}
      {at('weather.mode') !== 'off' && <>
        {row('Rain', 'weather.rain', num('weather.rain', 'rain'))}
        {row('Wetness', 'weather.wetness', <span>{at('weather.wetness') === null || at('weather.wetness') === undefined
          ? <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('weather.wetness', Number(at('weather.rain') ?? 0.5))}>{t('= rain — set')}</button>
          : <>{num('weather.wetness', 'wetness')} <button type="button" className="ga-btn ga-btn-xs" onClick={() => put('weather.wetness', null)}>{t('= rain')}</button></>}</span>)}
        {row('Wind toward (°)', 'weather.wind_deg', num('weather.wind_deg', 'wind_deg', 15))}
        {row('Wind', 'weather.wind', num('weather.wind', 'wind'))}
      </>}
      <p className="ga-hint">{t('Rain in the 3D world and the same weather in every prompt. Fixed = always; season = only in the seasons whose weather is rain (Setup → Calendar & seasons). Wetness is how wet streets, roofs and props look (puddles: per terrain kind, rain shelter: per prop); rain 0 with wetness > 0 is "after the rain" — dry weather, wet streets. Off = no weather at all, the world looks and sounds as before. Changes ease in over about 10 seconds.')}</p>
    </>)}
    <WorldLightsPanel />
    {section('Tone map', 'tonemap', <>
      {row('Mapper', 'tonemap.mapper', <select className="ga-input" value={String(at('tonemap.mapper'))}
        onChange={e => put('tonemap.mapper', e.target.value)}>
        {cat.tonemappers.map(m => <option key={m} value={m}>{m}</option>)}
      </select>)}
      {row('Exposure', 'tonemap.exposure', num('tonemap.exposure', 'exposure'))}
    </>)}
  </div>
}
