/**
 * The HARD BORDERS of the world, drawn over the map — display only.
 *
 * Everything here comes from the server: the rotated blocker boxes and the
 * barrier rings of `GET /play/terrain` → `blockers`
 * (`app/core/walk_blockers.snapshot`), and the leaks of the last enclosure
 * check (`GET /world/enclosure`). The editor computes no fill, no union and
 * no intersection; it only places what it is given (`blockerBoxCorners` is
 * the server's own rotation, mirrored).
 *
 * The layer takes no pointer events: it is a picture of what walkers cannot
 * cross, laid over whatever tool is in hand.
 */
import { useI18n } from '../../i18n/I18nProvider'
import { useMapView } from './MapCanvas'
import { blockerBoxCorners, worldPolyToPath, worldToScreen } from './mapMath'
import type { Blockers, EnclosureLeak } from './mapTypes'

const COL_PROP = '#f85149'
const COL_ALONG = '#ff9f43'
const COL_BARRIER = '#f85149'
const COL_EDGE = '#e3b341'
const COL_LEAK = '#ff4dd2'
const COL_START = '#58a6ff'
const LABEL_BG = 'rgba(13,17,23,0.85)'

/** A box smaller than this on screen is drawn as a dot — the outline of a
 *  post at overview zoom is a smudge, but where it stands still matters. */
const BOX_MIN_PX = 3

interface BlockerLayerProps {
  blockers: Blockers | null | undefined
  /** Hide the saved world edge — while a draft of it is on the map, two rings
   *  would read as two edges. */
  hideEdge?: boolean
  leaks?: EnclosureLeak[]
  /** Where the last check started, drawn as a small cross. */
  start?: [number, number] | null
}

export function BlockerLayer({ blockers, hideEdge, leaks, start }: BlockerLayerProps) {
  const { t } = useI18n()
  const { view, w, h } = useMapView()
  const edge = !hideEdge && blockers?.walk_bounds && blockers.walk_bounds.length >= 3
    ? blockers.walk_bounds : null
  const px = view.pxPerM
  return (
    <g pointerEvents="none">
      {/* Outside the world edge: the whole canvas minus the ring, darkened. */}
      {edge ? (
        <>
          <path
            d={`M-10 -10 H${w + 10} V${h + 10} H-10 Z ` + worldPolyToPath(edge, view, w, h)}
            fill="rgba(0,0,0,0.45)" fillRule="evenodd" />
          <path d={worldPolyToPath(edge, view, w, h)} fill="none"
            stroke={COL_EDGE} strokeWidth={3} />
        </>
      ) : null}
      {(blockers?.barriers || []).map((b) => (
        b.polygon.length >= 3 ? (
          <path key={'bar' + b.id} d={worldPolyToPath(b.polygon, view, w, h)}
            fill="none" stroke={COL_BARRIER} strokeWidth={1.5}
            strokeDasharray={b.inside_places ? undefined : '6 3'} strokeOpacity={0.9} />
        ) : null
      ))}
      {(blockers?.boxes || []).map((b, i) => {
        const along = b.src === 'along'
        const col = along ? COL_ALONG : COL_PROP
        if (Math.max(b.half_w, b.half_d) * 2 * px < BOX_MIN_PX) {
          const s = worldToScreen(b.x, b.z, view, w, h)
          if (s.x < -4 || s.y < -4 || s.x > w + 4 || s.y > h + 4) return null
          return <circle key={'bx' + i} cx={s.x} cy={s.y} r={1.5} fill={col} />
        }
        const corners = blockerBoxCorners(b)
        if (!corners.length) return null
        return (
          <path key={'bx' + i} d={worldPolyToPath(corners, view, w, h)}
            fill={col} fillOpacity={0.18} stroke={col}
            strokeWidth={along ? 1.25 : 2} strokeDasharray={along ? '4 2' : undefined} />
        )
      })}
      {start ? (() => {
        const s = worldToScreen(start[0], start[1], view, w, h)
        return (
          <g stroke={COL_START} strokeWidth={2}>
            <line x1={s.x - 7} y1={s.y} x2={s.x + 7} y2={s.y} />
            <line x1={s.x} y1={s.y - 7} x2={s.x} y2={s.y + 7} />
          </g>
        )
      })() : null}
      {(leaks || []).map((l, i) => {
        const s = worldToScreen(l.x, l.z, view, w, h)
        const r = Math.max(8, (l.width_m / 2) * px)
        return (
          <g key={'lk' + i}>
            <circle cx={s.x} cy={s.y} r={r} fill="none" stroke={COL_LEAK}
              strokeWidth={2.5} />
            <text x={s.x} y={s.y - r - 4} textAnchor="middle" fontSize={11}
              fill={COL_LEAK} stroke={LABEL_BG} strokeWidth={3} paintOrder="stroke">
              {t('leak {w} m').replace('{w}', l.width_m.toFixed(2))}
            </text>
          </g>
        )
      })}
    </g>
  )
}
