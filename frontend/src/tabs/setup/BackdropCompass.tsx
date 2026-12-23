import { useI18n } from '../../i18n/I18nProvider'
import { compassPoint, ownerOf, type BackdropCatalog } from './backdropMath'
import { directionName, directionShort, sectionColour } from './backdropLabels'
import type { Json } from './schemaValues'

const INNER = 44, OUTER = 100
/** Half the width of a segment and the gap beside it, in degrees. */
const HALF = 22.5, GAP = 1.2

function wedge(cat: BackdropCatalog, word: string): string {
  const at = (radius: number, turn: number) => compassPoint(cat, word, radius, turn).map(v => v.toFixed(2)).join(' ')
  const side = HALF - GAP
  // Degrees grow from south over east to north: against the clock on the screen.
  return `M${at(OUTER, -side)}A${OUTER} ${OUTER} 0 0 0 ${at(OUTER, side)}L${at(INNER, side)}A${INNER} ${INNER} 0 0 1 ${at(INNER, -side)}Z`
}

/** The horizon from above, north up. A click on a direction reports it. */
export function BackdropCompass({ cat, sections, selected, label, onPick }: {
  cat: BackdropCatalog
  sections: Json[]
  selected: number
  /** What a section is called. */
  label: (index: number) => string
  onPick: (word: string) => void
}) {
  const { t } = useI18n()
  // The SVG takes no part in the lock of the page's fieldset while a save runs.
  const pick = (el: Element, word: string) => { if (!el.closest('fieldset:disabled')) onPick(word) }
  return <svg className="ga-bd-compass" viewBox="-104 -104 208 208" role="group" aria-label={t('Directions')}>
    {cat.segments.map(word => {
      const owner = ownerOf(cat, sections, word)
      const [x, y] = compassPoint(cat, word, (INNER + OUTER) / 2)
      return <g key={word} role="button" tabIndex={0} data-direction={word} data-owner={owner < 0 ? undefined : owner + 1}
        aria-pressed={owner >= 0 && owner === selected}
        aria-label={`${directionName(t, word)}: ${owner < 0 ? t('empty') : label(owner)}`}
        className={owner < 0 ? 'is-empty' : owner === selected ? 'is-selected' : undefined}
        onClick={e => pick(e.currentTarget, word)}
        onKeyDown={e => {
          if (e.key !== 'Enter' && e.key !== ' ') return
          e.preventDefault()
          pick(e.currentTarget, word)
        }}>
        <path d={wedge(cat, word)} style={owner < 0 ? undefined : { fill: sectionColour(owner) }} />
        <text x={x} y={y - (owner < 0 ? 0 : 5)}>{directionShort(t, word)}</text>
        {owner >= 0 && <text x={x} y={y + 11} className="ga-bd-number">{owner + 1}</text>}
      </g>
    })}
    <path className="ga-bd-needle" d="M0 -30L9 6L0 0L-9 6Z" />
  </svg>
}
