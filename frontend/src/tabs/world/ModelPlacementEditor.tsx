import type { ReactNode } from 'react'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { AXES, type PlacementDraft } from './modelPlacement'

type LengthField = 'offset_x' | 'offset_y' | 'offset_z' | 'width_m' | 'walk_y'

interface Props {
  /** From `useRecordDraft`; the owner keeps it, because its viewer shows the draft. */
  record: {
    draft: PlacementDraft
    set: (patch: Partial<PlacementDraft>) => void
    dirty: boolean
    saving: boolean
    discard: () => void
  }
  onSave: () => void
  room: boolean
  /** The Save starts a Blender run (`bakesSurface`). */
  bakes?: boolean
  /** An area location: its model IS the ground, so there is no height offset. */
  area?: boolean
  /** The width that counts while none is declared (building: the location's own). */
  fallbackWidthM?: number
  /** Why the rotation rests; '' = it does not. */
  rotationRests?: string
  /** Shows what a length measures while its field is edited. */
  bindMeasure?: (key: 'walk_y' | 'offset_y' | 'model_width') => { onFocus: () => void; onBlur: () => void }
  children?: ReactNode
}

/** The fields that place a model, of a building or of a room, with their one Save. */
export function ModelPlacementEditor({ record, onSave, room, bakes = false, area = false, fallbackWidthM = 0, rotationRests = '', bindMeasure, children }: Props) {
  const { t } = useI18n()
  const { draft, set } = record
  const lengths: { key: LengthField; label: string; hint: string; min?: number; max: number; step: number; empty?: string }[] = [
    ...(room ? [] : [
      // The model of an area location IS the terrain, so its walkable surface belongs on the level-0 floor.
      ...(area ? [] : [{ key: 'offset_y' as const, label: t('Height offset (m)'), hint: t('Vertical: negative sinks the model into the terrain.'), min: -500, max: 500, step: 0.05 }]),
      { key: 'offset_x' as const, label: t('Shift X (m)'), hint: t('Tile plane, world axes after the yaw: + = east.'), min: -500, max: 500, step: 0.05 },
      { key: 'offset_z' as const, label: t('Shift Z (m)'), hint: t('Tile plane, world axes after the yaw: + = south.'), min: -500, max: 500, step: 0.05 },
    ]),
    room ? { key: 'width_m', label: t('Room width (m)'), min: 0, max: 500, step: 0.5, empty: '—',
      hint: t('Real-world width of the room (largest side). Calibrate it against the reference figure instead of estimating: the diorama scales by this value like a prop does, so furniture, props and NPCs in the room share ONE scale. The room rectangle no longer affects it.') }
      : { key: 'width_m', label: t('Model width (m)'), min: 0, max: 500, step: 0.5, empty: fallbackWidthM > 0 ? fallbackWidthM.toFixed(1) : '—',
        hint: t('Real-world width of the building in metres (its largest side, measured after the yaw). Dial it against the 1.70 m reference figure. Empty = the location’s own width stands in.') },
    room ? { key: 'walk_y', label: t('Walkable floor (m)'), min: 0, max: 50, step: 0.05, empty: '—',
      hint: t('Walkable floor height (m): how high above the model’s lower edge a figure actually stands, in REAL metres. Modelled floors (a podium, a sunken lounge, a hole in the mesh) cannot be read off a mesh, and nothing guesses it — switch on the calibration figure and dial until it stands on the visible floor. Empty = undeclared, 0 = the lower edge itself.') }
      : { key: 'walk_y', label: t('Walk height (m)'), min: -500, max: 500, step: 0.05, empty: '0',
        hint: area
          ? t('How high above the model’s lower edge the walkable ground lies, in REAL metres. THE dial of an area location: the ground always lands on the level-0 floor, so this value alone decides how deep the mesh hangs below it. Nothing measures it — set the calibration figure on the visible ground.')
          : t('How high above the model’s lower edge a figure stands, in REAL metres. Nothing measures it; 0 = the lower edge itself.') },
  ]
  const typed = (input: HTMLInputElement) => (Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null)
  const measured = (key: LengthField) =>
    (key === 'width_m' ? bindMeasure?.('model_width') : key === 'walk_y' || key === 'offset_y' ? bindMeasure?.(key) : undefined)
  return (
    <div className="ga-model-placement">
      {AXES.map((axis) => (
        <span key={axis} style={{ display: 'inline-flex', gap: 2, alignItems: 'center' }}>
          <button type="button" className="ga-btn ga-btn-sm" disabled={!!rotationRests} title={rotationRests || t('+90°')}
            onClick={() => set({ rotation: { ...draft.rotation, [axis]: ((draft.rotation[axis] || 0) + 90) % 360 } })}>
            ↻ {axis.toUpperCase()}
          </button>
          <input className="ga-input" type="number" min={-360} max={720} step={1} style={{ width: 62 }}
            aria-label={`${t('Rotation')} ${axis.toUpperCase()}`} disabled={!!rotationRests}
            title={rotationRests || t('Exact angle in degrees — free rotation for meshes that came out tilted.')}
            value={draft.rotation[axis] ?? ''}
            onChange={(e) => set({ rotation: { ...draft.rotation, [axis]: typed(e.target) } })} />
        </span>
      ))}
      {lengths.map(({ key, label, hint, min, max, step, empty }) => (
        <label key={key} title={hint}>
          {label}
          <input className="ga-input" type="number" min={min} max={max} step={step} style={{ width: 84 }}
            value={draft[key] ?? ''} placeholder={empty} {...measured(key)}
            onChange={(e) => set({ [key]: typed(e.target) })} />
        </label>
      ))}
      {!room && !draft.width_m && fallbackWidthM > 0 ? (
        <span className="ga-hint">{t('undeclared — boundary width {n} m').replace('{n}', fallbackWidthM.toFixed(1))}</span>
      ) : null}
      {children}
      <DetailToolbar inline saveKind={bakes ? 'blender' : undefined} dirty={record.dirty} saving={record.saving} onSave={onSave} onDiscard={record.discard} />
      <span className="ga-hint">{t('How this model stands. The preview shows a change at once; Save stores it.')}</span>
    </div>
  )
}
