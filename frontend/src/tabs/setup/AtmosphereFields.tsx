import { useId, type ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { isObj, type Catalog, type Obj, type Origin } from './atmosphereMath'
import { getAt, type Json } from './schemaValues'

/** atmosphere.WEATHER_MODES (Paket 4). */
const WEATHER_MODES = ['off', 'fixed', 'season'] as const
/** atmosphere.LIGHT_BUDGET: real lamps at once (Paket 3, contract § A17b). */
const LIGHT_BUDGET: [number, number] = [6, 32]

/**
 * The fields of one atmosphere — the world's or a zone's. Every field shows its EFFECTIVE value and where it
 * comes from; an edit stores an own value, "own ×" drops it again. A zone also inherits from the world.
 */
export function AtmosphereFields({ cat, values, own, origin, put, zone = false, children }: {
  cat: Catalog
  /** The resolved atmosphere. */
  values: Obj
  /** What is stored for this world or zone. */
  own: Obj
  origin: (path: string) => Origin
  /** Set (or with undefined drop) one own value at a dotted path. */
  put: (path: string, value: Json | undefined) => void
  zone?: boolean
  /** Shown between the weather and the tone map. */
  children?: ReactNode
}) {
  const { t } = useI18n()
  const at = (path: string) => getAt(values, path)
  const form = useId()
  const id = (path: string) => form + path
  const lim = (key: string) => cat.limits[key] ?? [0, 1]
  /** A part of a glow or height fog that no layer sets: the server refuses the other half alone. */
  const half = (path: string) => /^(sky\.horizon_glow|fog\.height)\./.test(path) && at(path) === undefined
  const num = (path: string, limit: string, step = 0.05) => {
    const [lo, hi] = lim(limit)
    return <input type="number" id={id(path)} className="ga-input" min={lo} max={hi} step={step} value={half(path) ? '' : Number(at(path) ?? 0)}
      onChange={e => { if (e.target.value !== '') put(path, Number(e.target.value)) }} />
  }
  const colour = (path: string) => <input type="color" id={id(path)} value={String(at(path) ?? '#000000')}
    onChange={e => put(path, e.target.value)} />
  const flag = (path: string) => <input type="checkbox" id={id(path)} checked={at(path) === true} onChange={e => put(path, e.target.checked)} />
  const row = (label: string, path: string, input: JSX.Element) => {
    const from = origin(path)
    // The label holds the name alone: a click on it must not press the button beside it.
    return <div className="ga-atm-field" key={path}>
      <span><label htmlFor={id(path)}>{t(label)}</label> {from === 'own'
        ? <button type="button" className="ga-btn ga-btn-xs" title={zone ? t('Drop the own value') : t('Back to the preset value')}
            onClick={() => put(path, undefined)}>{t('own')} ×</button>
        : <small className="ga-hint">{half(path) ? t('missing') : from === 'world' ? t('World') : t('preset')}</small>}</span>
      {input}
    </div>
  }
  const hour = at('visual_hour')
  const hourMode = Array.isArray(hour) ? 'range' : typeof hour === 'number' ? 'fixed' : 'follow'
  const glow = at('sky.horizon_glow')
  const height = at('fog.height')
  const fogEnd = Number(at('fog.end_m')), fogStart = Number(at('fog.start_m'))
  const section = (title: string, group: string, body: JSX.Element) => <fieldset className="ga-atm-section" key={group}>
    <legend>{t(title)} {group in own && <button type="button" className="ga-btn ga-btn-xs" onClick={() => put(group, undefined)}>
      {zone ? t('Drop own values') : t('Reset to preset')}</button>}</legend>
    <div className="ga-atm-grid">{body}</div>
  </fieldset>
  return <>
    {section('Time and daylight', 'visual_hour', <>
      {row('Visible hour', 'visual_hour', <select id={id('visual_hour')} className="ga-input" value={hourMode} onChange={e => {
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
      {row('Horizon glow', 'sky.horizon_glow', <input type="checkbox" id={id('sky.horizon_glow')} checked={isObj(glow)}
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
      {row('Height fog', 'fog.height', <input type="checkbox" id={id('fog.height')} checked={isObj(height)}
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
        : <><input type="number" id={id('light_budget')} className="ga-input" min={LIGHT_BUDGET[0]} max={LIGHT_BUDGET[1]} step={1} value={Number(at('light_budget'))}
            onChange={e => { if (e.target.value !== '' && Number.isInteger(e.target.valueAsNumber))
              put('light_budget', Math.min(LIGHT_BUDGET[1], Math.max(LIGHT_BUDGET[0], e.target.valueAsNumber))) }} />
          {' '}<button type="button" className="ga-btn ga-btn-xs" onClick={() => put('light_budget', null)}>{t('unset')}</button></>}</span>)}
      <p className="ga-hint">{t('How many lamps may light at once (6–32), chosen by their effect on the view; the rest keep their halo and a light pool on the ground. Unset = today: the six nearest, no light pools. The player\'s graphics option caps it (low 6, medium 16, high 32).')}</p>
    </>)}
    {section('Weather', 'weather', <>
      {row('Mode', 'weather.mode', <select id={id('weather.mode')} className="ga-input" value={String(at('weather.mode') ?? 'off')}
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
    {children}
    {section('Tone map', 'tonemap', <>
      {row('Mapper', 'tonemap.mapper', <select id={id('tonemap.mapper')} className="ga-input" value={String(at('tonemap.mapper'))}
        onChange={e => put('tonemap.mapper', e.target.value)}>
        {cat.tonemappers.map(m => <option key={m} value={m}>{m}</option>)}
      </select>)}
      {row('Exposure', 'tonemap.exposure', num('tonemap.exposure', 'exposure'))}
    </>)}
  </>
}
