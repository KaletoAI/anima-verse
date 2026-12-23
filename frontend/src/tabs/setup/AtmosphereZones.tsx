import { useEffect, useRef, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { AtmosphereFields } from './AtmosphereFields'
import { AtmospherePreset } from './AtmospherePreset'
import { dropValue, GROUPS, isObj, putValue, refusedZones, resolveZone, zoneId, zoneOrigins, type Catalog, type Obj } from './atmosphereMath'
import { AtmosphereZoneMap } from './AtmosphereZoneMap'
import type { Json } from './schemaValues'
import { readOutline, type Pt } from './zoneOutline'

/** A number typed freely (a lone "-" survives); a readable one is reported at once, the rest is the server's to judge. */
function NumberBox({ label, value, limits, step, onChange }: {
  label: string; value: number; limits: [number, number]; step: number; onChange: (value: number) => void
}) {
  const [text, setText] = useState(String(value))
  const [shown, setShown] = useState(value)
  if (shown !== value) { // changed from outside (Revert) or by the last keystroke
    setShown(value)
    if (text === '' || Number(text) !== value) setText(String(value))
  }
  return <label className="ga-atm-field"><span>{label}</span>
    <input type="number" className="ga-input" min={limits[0]} max={limits[1]} step={step} value={text}
      onChange={e => {
        setText(e.target.value)
        if (e.target.value !== '') onChange(Number(e.target.value))
      }}
      onBlur={() => setText(String(value))} />
  </label>
}

/** The map stands beside the list (game-admin.css, .ga-atm-zone-cols). */
const BESIDE = '(min-width: 1100px)'

/** What tells the rows apart: the id, or the place of an entry without one. */
const keyOf = (zone: Obj, index: number): string => (typeof zone.id === 'string' && zone.id ? zone.id : `#${index}`)
const number = (value: Json | undefined, unset: number): number => (typeof value === 'number' ? value : unset)

/**
 * The atmosphere zones (atmosphere.zones, app/core/atmosphere.py): areas with a look of their own, laid over the world's. Everything stays in the page's values until Save at the top.
 */
export function AtmosphereZones({ cat, world, stored, refusal, visible, onChange }: {
  cat: Catalog
  /** The world's own atmosphere values. */
  world: Obj
  /** The zone list of the page's values. */
  stored: Json[]
  /** Why the server refused the last save, '' when it did not. */
  refusal: string
  /** The sub-tab is open: only then can a row be scrolled to. */
  visible: boolean
  onChange: (zones: Json[]) => void
}) {
  const { t } = useI18n()
  const zones = stored.map(zone => (isObj(zone) ? zone : {}))
  const [selected, setSelected] = useState('')
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const [deleting, setDeleting] = useState<string | null>(null)
  const list = useRef<HTMLDivElement | null>(null)
  const refused = refusedZones(cat, refusal, zones)
  const refusedKey = refused.at.length ? keyOf(zones[refused.at[0]], refused.at[0]) : ''

  // A refused save leads to the zone it is about.
  useEffect(() => {
    if (!refusedKey || !visible) return
    setSelected(refusedKey)
    setOpen(old => new Set(old).add(refusedKey))
    list.current?.querySelector('[data-refused]')?.scrollIntoView({ block: 'center' })
  }, [refusal, refusedKey, visible])

  /** A click on the map brings the zone's row into view, unless that would move the map away. */
  const select = (key: string) => {
    setSelected(key)
    if (!window.matchMedia(BESIDE).matches) return
    const row = [...list.current?.children ?? []].find(el => el.getAttribute('data-zone') === key)
    row?.scrollIntoView({ block: 'nearest' })
  }
  const replace = (index: number, next: Obj) => onChange(stored.map((zone, i) => (i === index ? next : zone)))
  const toggle = (key: string) => setOpen(old => {
    const next = new Set(old)
    if (!next.delete(key)) next.add(key)
    return next
  })
  const create = (polygon: Pt[]) => {
    let n = zones.length + 1
    while (zones.some(zone => zone.label === `${t('Zone')} ${n}`)) n++
    const id = zoneId(zones)
    onChange([...stored, { id, label: `${t('Zone')} ${n}`, polygon }])
    setSelected(id)
  }
  const deletingAt = zones.findIndex((zone, i) => keyOf(zone, i) === deleting)

  return <section className="ga-atm-zones">
    <p className="ga-hint">{t('Areas of the world with a look and weather of their own. What a zone does not set, it takes from the world. The transition lies outside the outline; where zones overlap, the higher priority lies on top.')}</p>
    <ConfirmDialog open={deletingAt >= 0} title={t('Delete this zone?')}
      message={t('“{name}” and its values go; the area gets the look of the world again. It is final with Save.')
        .replace('{name}', () => String(zones[deletingAt]?.label ?? deleting))}
      confirmLabel={t('Delete')} danger
      onConfirm={() => { onChange(stored.filter((_, i) => i !== deletingAt)); setDeleting(null) }}
      onClose={() => setDeleting(null)} />
    <div className="ga-atm-zone-cols">
      <div className="ga-atm-zone-list" ref={list}>
        {zones.length === 0 && <p className="ga-hint">{t('No zones: the world looks the same everywhere.')}</p>}
        {zones.map((zone, i) => {
          const key = keyOf(zone, i)
          const isRefused = refused.at.includes(i)
          const ownGroups = GROUPS.filter(g => g in zone)
          const values = open.has(key)
          return <article key={key} className={'ga-atm-zone' + (key === selected ? ' is-selected' : '')}
            data-zone={key} data-refused={isRefused || undefined}
            onFocus={() => setSelected(key)} onPointerDown={() => setSelected(key)}>
            {isRefused && <p role="alert" className="ga-atm-refused">{t('Not saved')}: {refused.reason}</p>}
            <div className="ga-atm-grid">
              <label className="ga-atm-field"><span>{t('Name')}</span>
                <input className="ga-input" maxLength={cat.zones.label_len} value={typeof zone.label === 'string' ? zone.label : ''}
                  onChange={e => replace(i, { ...zone, label: e.target.value })} /></label>
              <AtmospherePreset cat={cat} own={zone} zone onChoose={next =>
                replace(i, { ...Object.fromEntries(Object.entries(zone).filter(([k]) => k !== 'preset' && !(GROUPS as readonly string[]).includes(k))), ...next })} />
              <NumberBox label={t('Transition (m)')} value={number(zone.blend_m, cat.zones.blend_default)} limits={cat.zones.blend_m} step={5}
                onChange={v => replace(i, { ...zone, blend_m: v })} />
              <NumberBox label={t('Priority')} value={number(zone.priority, 0)} limits={cat.zones.priority} step={1}
                onChange={v => replace(i, { ...zone, priority: v })} />
            </div>
            <div className="ga-atm-zone-actions">
              <button type="button" className="ga-btn ga-btn-sm" aria-expanded={values} onClick={() => toggle(key)}>
                {values ? '▾' : '▸'} {t('Values')}</button>
              <small className="ga-hint">{ownGroups.length ? t('own') + ': ' + ownGroups.join(', ') : t('no own values')}</small>
              <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" onClick={() => setDeleting(key)}>{t('Delete')}</button>
            </div>
            {values && <AtmosphereFields cat={cat} values={resolveZone(cat, world, zone)} own={zone} zone
              origin={zoneOrigins(cat, zone)} put={(path, value) => replace(i, value === undefined
                ? dropValue(zone, path, own => resolveZone(cat, world, own)) : putValue(zone, path, value))} />}
          </article>
        })}
      </div>
      <AtmosphereZoneMap limits={cat.zones} selected={selected} onSelect={select} onCreate={create}
        zones={zones.map((zone, i) => ({
          key: keyOf(zone, i), label: typeof zone.label === 'string' ? zone.label : '', outline: readOutline(zone.polygon),
          blend: number(zone.blend_m, cat.zones.blend_default), priority: number(zone.priority, 0),
        }))}
        onOutline={(key, polygon) => {
          const index = zones.findIndex((zone, i) => keyOf(zone, i) === key)
          if (index >= 0) replace(index, { ...zones[index], polygon })
        }} />
    </div>
  </section>
}
