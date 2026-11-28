/**
 * PlanToolbar — the vertical 44 px icon strip left of the floor plan. Purely
 * presentational: every handler and all state live in RoomLayoutEditor, the
 * toolbar only decides which single panel button is highlighted (`current` or
 * `armed`).
 * The groups run top-down from the outermost shape inwards: Select, the
 * LOCATION BOUNDARY (the plot), the BUILDING tools (the house on it) — both
 * only when the editor may write map3d — the ROOM tools (including markers and
 * props), and Check (findings). Each button stands for exactly ONE panel in the
 * inspector dock; sub-actions live in an action row at the top of that panel.
 * Tooltips carry the explanations that used to sit as hint texts and checkbox
 * labels next to the plan.
 */
import { useI18n } from '../../i18n/I18nProvider'
import { STAIR_MAX } from './planGeometry'
import { panelForMode, type PlanPanel } from './planTools'

/** Click-to-place modes of the floor-plan editor ('' = plain selection). */
export type PlanMode = '' | 'marker' | 'marker-move' | 'outline'
  | 'elevator' | 'stairs' | 'door' | 'window' | 'draw-room' | 'curve'
  | 'boundary-door' | 'boundary' | 'hull-door'

function Tool({ icon, title, onClick, state,
  danger = false, badge }: {
  icon: string
  title: string
  onClick: () => void
  state?: 'current' | 'armed'
  danger?: boolean
  badge?: number
}) {
  const cls = state === 'armed'
    ? ' ga-btn-primary'
    : state === 'current'
      ? ' ga-plan-tool-current'
      : ''
  return (
    <button
      type="button"
      className={`ga-btn ga-btn-sm${cls}${danger ? ' ga-btn-danger' : ''}`}
      title={title}
      onClick={onClick}
    >
      {icon}
      {badge ? <span className="ga-plan-badge">{badge}</span> : null}
    </button>
  )
}

interface PlanToolbarProps {
  mode: PlanMode
  panel: PlanPanel
  armedProp: boolean
  findingCount: number
  /** The LOCATION BOUNDARY exists (`map3d.boundary`, ≥ 3 points). Without one
   *  there are no vertices to drag — the seed button in the Plot panel or the
   *  status line is the way in, and clicking opens the Plot panel instead of
   *  arming a gesture on the pin square that stands in for a boundary nobody
   *  drew. */
  hasBoundary: boolean
  hasElevator: boolean
  /** How many staircases the location has at all — the tooltip of the stair
   *  tool would otherwise be the only place the 8-flight cap shows up. */
  stairCount: number
  /** The storey the editor is standing on: a new stair flight starts THERE and
   *  ends one above (and in the Storey panel, the 🏗 pen draws the footprint OF
   *  that storey, § G). */
  editLevel: number
  /** Show the building group at all (the editor got an onMap3d writer). */
  building: boolean
  onSelectTool: () => void
  onPlotTool: () => void
  onStoreyTool: () => void
  onElevatorTool: () => void
  onStairsTool: () => void
  onRoomTool: () => void
  onOpeningsTool: () => void
  onMarkersTool: () => void
  onPropsTool: () => void
  onFindingsTool: () => void
}

export function PlanToolbar({
  mode, panel, armedProp, findingCount,
  hasBoundary, hasElevator, stairCount, editLevel, building,
  onSelectTool, onPlotTool, onStoreyTool, onElevatorTool, onStairsTool,
  onRoomTool, onOpeningsTool, onMarkersTool, onPropsTool, onFindingsTool,
}: PlanToolbarProps) {
  const { t } = useI18n()
  // NO SCALE-ANCHOR LOCK since contract v6 Nr. 2: a room layout carries its
  // own metres, so no tool here waits for a plan width any more.
  const stateFor = (p: PlanPanel): 'current' | 'armed' | undefined => {
    if (panel !== p) return undefined
    const armed = panelForMode(mode) === p || (p === 'props' && armedProp)
    return armed ? 'armed' : 'current'
  }

  return (
    <div className="ga-plan-toolbar">
      <Tool
        icon="↖"
        state={stateFor('select')}
        onClick={onSelectTool}
        title={t('Select — click shapes on the plan; no tool armed.')}
      />
      {building ? (
        <>
          <span className="ga-plan-toolbar-group">{t('Plot')}</span>
          {/* The LOCATION BOUNDARY — the plot itself, not the house on it.
              It is edited with the very gesture the map tab uses, and it is
              first in the strip because it is the outermost of the three
              shapes on this plan. */}
          <Tool
            icon="🟩"
            state={stateFor('plot')}
            onClick={onPlotTool}
            title={hasBoundary
              ? t('Edit the location boundary — the green outline of the plot itself. Drag a vertex to move it, click an edge to insert one, double-click a vertex to remove it. Saved immediately, like on the map tab.')
              : t('No boundary drawn yet — use “Draw boundary” in the Plot panel or the status line to lay down a first square, then reshape it here.')}
          />
          <span className="ga-plan-toolbar-group">{t('Build')}</span>
          <Tool
            icon="▤"
            state={stateFor('storey')}
            onClick={onStoreyTool}
            title={t('Storey settings — floor and wall textures, the footprint of this storey, contour doors.')}
          />
          <Tool
            icon="🛗"
            state={stateFor('elevator')}
            danger={hasElevator}
            onClick={onElevatorTool}
            title={hasElevator
              ? t('Remove the elevator — the shaft disappears from every level.')
              : t('Place the elevator with one click — it serves ALL levels (the client builds the shaft).')}
          />
          {/* A staircase is placed per STOREY JUMP, unlike the elevator: the
              click drops a flight that starts on the level being edited and
              arrives one storey up. Turning and removing happen on the
              selected flight, in the Stairs panel. */}
          <Tool
            icon="🪜"
            state={stateFor('stairs')}
            onClick={onStairsTool}
            title={t('Place a staircase with one click — it starts at the level you are editing and leads ONE storey up (a climb over two storeys needs two flights). Click the symbol on the plan to turn or remove it. Now: level {level} → {up}, {n} of {max} flights placed.')
              .replace('{level}', String(editLevel))
              .replace('{up}', String(editLevel + 1))
              .replace('{n}', String(stairCount))
              .replace('{max}', String(STAIR_MAX))}
          />
        </>
      ) : null}

      <span className="ga-plan-toolbar-group">{t('Room')}</span>
      <Tool
        icon="⬠"
        state={stateFor('room')}
        onClick={onRoomTool}
        title={t('Room — shape, rotation, walls, floor and surfaces of the selected room.')}
      />
      <Tool
        icon="🚪"
        state={stateFor('openings')}
        onClick={onOpeningsTool}
        title={t('Doors & windows — place openings on room edges and set the location defaults.')}
      />
      <Tool
        icon="🎯"
        state={stateFor('markers')}
        onClick={onMarkersTool}
        title={t('Place a marker — then click inside the room; a character taking a pose of this place type is seated on it.')}
      />
      <Tool
        icon="🪑"
        state={stateFor('props')}
        onClick={onPropsTool}
        title={t('Show the prop library in the panel next to the plan.')}
      />

      <span className="ga-plan-toolbar-group">{t('Check')}</span>
      <Tool
        icon="⚠"
        state={stateFor('findings')}
        badge={findingCount}
        onClick={onFindingsTool}
        title={t('Findings — legend, warnings and server findings for this floor plan.')}
      />
    </div>
  )
}
