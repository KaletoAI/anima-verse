import { useEffect, useRef, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { isObj, type Obj } from './atmosphereMath'
import { BackdropCompass } from './BackdropCompass'
import { directionShort, sectionColour } from './backdropLabels'
import {
  addSection, clickDirection, directionsOf, freeDirections, readBackdrop, refusedBackdrop, removeSection, resolveSection,
  switchBackdrop, towersTooClose, type Backdrop, type BackdropCatalog,
} from './backdropMath'
import { NumberBox } from './NumberBox'
import type { Json } from './schemaValues'

const STYLES: Record<string, string> = { mountains: 'Mountains', skyline: 'City skyline' }
/** The number dials: label and step. What a style has and the limits come from the catalogue. */
const NUMBERS: Record<string, [string, number]> = {
  height_m: ['Height (m)', 5], tower_min_m: ['Lowest tower (m)', 5], density: ['Density', 0.05], seed: ['Seed', 1],
  air_traffic: ['Flying cars (lanes)', 1], air_traffic_density: ['Density of the flying cars', 0.05],
}

/**
 * The far backdrop (app/core/backdrop.py, contract § A17, § A17c): what stands at the horizon in which direction.
 * Everything stays in the page's values until Save at the top.
 */
export function BackdropSetup({ cat, values, refusal, visible, onChange }: {
  cat: BackdropCatalog
  values: Json
  /** Why the server refused the last save, '' when it did not. */
  refusal: string
  /** The sub-tab is open: only then can a section be scrolled to. */
  visible: boolean
  onChange: (next: Backdrop) => void
}) {
  const { t } = useI18n()
  const state = readBackdrop(values)
  const { on, sections } = state
  const [chosen, setChosen] = useState(0)
  const [deleting, setDeleting] = useState(-1)
  /** Why the last click on the compass did nothing; it speaks of these values only (an edit, Revert). */
  const [blocked, setBlocked] = useState<{ text: string; values: Json } | null>(null)
  const note = blocked?.values === values ? blocked.text : ''
  const setNote = (text: string) => setBlocked({ text, values })
  const list = useRef<HTMLDivElement | null>(null)
  const selected = Math.min(chosen, sections.length - 1)
  const refused = refusedBackdrop(refusal)
  const refusedAt = refused ? refused.at : -1

  // A refused save leads to the section it is about.
  useEffect(() => {
    if (!refusal || refusedAt < 0 || !visible) return
    setChosen(refusedAt)
    list.current?.children[refusedAt]?.scrollIntoView({ block: 'center' })
  }, [refusal, refusedAt, visible])

  const styleName = (style: Json) => (STYLES[String(style)] ? t(STYLES[String(style)]) : String(style))
  const title = (index: number) => {
    const words = directionsOf(cat, sections[index])
    return styleName(resolveSection(cat, sections[index]).style) + ' – '
      + (words.length === cat.segments.length ? t('all around') : words.map(word => directionShort(t, word)).join(', '))
  }
  const pick = (word: string) => {
    if (selected < 0) { setNote(t('Add a section first.')); return }
    const got = clickDirection(cat, sections, selected, word)
    if ('sections' in got) onChange({ on, sections: got.sections })
    else setNote(t('This is the last direction of section {n}: a section needs one. Give it another first, or delete it.')
      .replace('{n}', String(got.blocked + 1)))
  }
  const more = addSection(cat, sections)
  const free = freeDirections(cat, sections)

  return <section className="ga-backdrop">
    <p className="ga-hint">{t('What stands at the horizon, direction by direction: pure optics, nobody ever walks there. Its colour follows the sky at the place looked at, also inside a zone. Where two sections touch, they overlap by a few degrees.')}</p>
    <ConfirmDialog open={deleting >= 0 && deleting < sections.length} title={t('Delete this section?')}
      message={(sections.length === 1
        ? t('“{name}” and its values go, and the far backdrop is switched off. It is final with Save.')
        : t('“{name}” and its values go; its directions are empty then. It is final with Save.'))
        .replace('{name}', () => (deleting >= 0 && deleting < sections.length ? title(deleting) : ''))}
      confirmLabel={t('Delete')} danger
      onConfirm={() => { onChange(removeSection(state, deleting)); setDeleting(-1) }}
      onClose={() => setDeleting(-1)} />
    <div className="ga-atm-zone-actions">
      <label className="ga-bd-switch"><input type="checkbox" checked={on}
        onChange={e => onChange(switchBackdrop(cat, state, e.target.checked))} /> {t('Draw the far backdrop')}</label>
      {!on && sections.length > 0 && <small className="ga-hint">{t('Switched off: the sections are kept, but not drawn.')}</small>}
    </div>
    {refused && refusedAt < 0 && <p role="alert" className="ga-atm-refused">{t('Not saved')}: {refused.reason}</p>}
    <div className="ga-bd-cols">
      <div className="ga-bd-side">
        <BackdropCompass cat={cat} sections={sections} selected={selected} onPick={pick}
          label={index => `${t('section {n}').replace('{n}', String(index + 1))}, ${styleName(resolveSection(cat, sections[index]).style)}`} />
        <p className="ga-hint">{selected < 0 ? t('No section: the horizon is empty.')
          : t('A click gives the direction to section {n} or takes it away again.').replace('{n}', String(selected + 1))}</p>
        <p role="status" className="ga-atm-refused">{note}</p>
      </div>
      <div className="ga-bd-main">
        <div className="ga-atm-zone-list" ref={list}>
          {sections.map((section, i) => <SectionCard key={i} cat={cat} section={section} number={i + 1} title={title(i)}
            styleName={styleName} selected={i === selected} reason={refused && refusedAt === i ? refused.reason : ''}
            onSelect={() => { if (i !== selected) { setChosen(i); setNote('') } }} onDelete={() => setDeleting(i)}
            onChange={next => onChange({ on, sections: sections.map((other, k) => (k === i ? next : other)) })} />)}
        </div>
        <div className="ga-atm-zone-actions">
          <button type="button" className="ga-btn ga-btn-sm" disabled={!more} onClick={() => {
            if (!more) return
            onChange({ on, sections: more })
            setChosen(more.length - 1)
          }}>+ {t('Add section')}</button>
          <small className="ga-hint">{free.length
            ? t('Empty directions: {names}').replace('{names}', free.map(word => directionShort(t, word)).join(', '))
            : t('No direction is free: take one away from a section first.')}</small>
        </div>
      </div>
    </div>
  </section>
}

function SectionCard({ cat, section, number, title, styleName, selected, reason, onSelect, onDelete, onChange }: {
  cat: BackdropCatalog
  section: Json
  number: number
  title: string
  styleName: (style: Json) => string
  selected: boolean
  /** Why the server refused this section, '' when it did not. */
  reason: string
  onSelect: () => void
  onDelete: () => void
  onChange: (next: Obj) => void
}) {
  const { t } = useI18n()
  const all = resolveSection(cat, section)
  const style = String(all.style)
  const put = (key: string, value: Json) => onChange({ ...(isObj(section) ? section : {}), [key]: value })
  const palette = Array.isArray(all.palette) ? all.palette.map(String) : []
  const dials = (cat.styles[style] ?? []).filter(key => key !== 'air_traffic_density' || Number(all.air_traffic) > 0)
  return <article className={'ga-atm-zone ga-bd-section' + (selected ? ' is-selected' : '')} data-section={number}
    data-refused={reason ? true : undefined} onFocus={onSelect} onPointerDown={onSelect}>
    <header className="ga-bd-title">
      <span className="ga-bd-chip" style={{ background: sectionColour(number - 1) }}>{number}</span>
      <strong>{title}</strong>
      <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" onClick={onDelete}>{t('Delete')}</button>
    </header>
    {reason && <p role="alert" className="ga-atm-refused">{t('Not saved')}: {reason}</p>}
    <div className="ga-atm-grid">
      <label className="ga-atm-field"><span>{t('Style')}</span>
        <select className="ga-input" value={style} onChange={e => put('style', e.target.value)}>
          {Object.keys(cat.styles).map(id => <option key={id} value={id}>{styleName(id)}</option>)}
        </select></label>
      {dials.filter(key => key in NUMBERS).map(key => <NumberBox key={key} value={Number(all[key])} limits={cat.limits[key]}
        label={t(key === 'height_m' && dials.includes('tower_min_m') ? 'Highest tower (m)' : NUMBERS[key][0])}
        step={NUMBERS[key][1]} onChange={value => put(key, value)} />)}
      {dials.includes('palette') && <div className="ga-atm-field ga-bd-palette" role="group" aria-label={t('Colours of the signs')}>
        <span>{t('Colours of the signs')}</span>
        <div>
          {palette.map((colour, i) => <span key={i}>
            <input type="color" value={colour} aria-label={`${t('Colour')} ${i + 1}`}
              onChange={e => put('palette', palette.map((other, k) => (k === i ? e.target.value : other)))} />
            {palette.length > 1 && <button type="button" className="ga-btn ga-btn-xs" aria-label={`${t('Remove')}: ${t('Colour')} ${i + 1}`}
              onClick={() => put('palette', palette.filter((_, k) => k !== i))}>×</button>}
          </span>)}
          {palette.length < cat.palette_max && <button type="button" className="ga-btn ga-btn-xs" aria-label={t('Add a colour')}
            onClick={() => put('palette', [...palette, palette[palette.length - 1] ?? '#ffffff'])}>+</button>}
        </div>
      </div>}
      {towersTooClose(cat, section) && <p role="alert" className="ga-hint">{t('The lowest tower must stay at least {n} m below the highest.')
        .replace('{n}', String(cat.tower_gap_m))}</p>}
    </div>
  </article>
}
