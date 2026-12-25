/**
 * RoomModelAdjust — how a room's 3D model stands, on the location's floor-plan tab: orientation fix, real width (it sets
 * the whole room's scale, § B2a), walkable floor height, and the water found in the model. ONE draft per model file with
 * its own Save, so that a Save bakes the walking surface at most once; the 3D preview shows the draft. The 🧍 toggle puts
 * the fixed 1.70 m reference figure into the room to dial against.
 *
 * The fields stand in `slot`, a node of the plan's inspector that comes and goes with its panels. The draft lives here:
 * a room with unsaved values that is not in the inspector shows a bar with its name, Save and Discard changes instead.
 *
 * The height OFFSET is not here — for rooms it lives in the plan (layout.model_offset_y). Full model management
 * (list/select/upload) stays in the room editor's 3D tab.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPatch, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { useDropGoneFields, useRecordDraft } from '../../lib/useDraft'
import { DetailToolbar } from '../../components/DetailToolbar'
import { SliderInput } from '../../components/SliderInput'
import { Model3DViewer } from '../characters/Model3DViewer'
import { WaterPanel, useModelWater } from '../props/WaterPanel'
import { draftRegions, waterChanges, waterEdit, waterFields, type WaterFields } from '../props/waterDraft'
import { ModelPlacementEditor } from './ModelPlacementEditor'
import { sameValue } from '../../lib/recordDraft'
import {
  AXES, bakesSurface, placementChanges, placementOf, savePlacement, turnOf, useShownPlacement, type PlacedModel, type PlacementDraft,
} from './modelPlacement'
import { notifyModel3dChanged, type Model3dChange } from './topDownSnapshot'

type AdjustDraft = PlacementDraft & WaterFields

interface StoredModel extends PlacedModel {
  filename: string
  active?: boolean
}

/** What the server baked out of the mesh: the lattice a figure stands on.
 *  `stale` = a surface exists, but the model or its orientation fix has
 *  changed since (spec-surface-height § 8). */
interface SurfaceStatus {
  state: string
  cols?: number
  rows?: number
  step?: number
}

export function RoomModelAdjust({ locationId, roomId, roomName, slot, onDirty, onPlacement,
                                  calibration = false, onCalibration,
                                  calibrationAt, onCalibrationAt,
                                  roomSizeM }: {
  locationId: string
  roomId: string
  roomName: string
  /** Where the fields stand; null = this room is not in the inspector now. */
  slot: HTMLElement | null
  onDirty: (roomId: string, dirty: boolean) => void
  /** The unsaved placement, for the scene preview; null = nothing is unsaved. */
  onPlacement: (roomId: string, changes: Partial<PlacementDraft> | null) => void
  /** Calibration figure showing in the 3D preview for THIS room. */
  calibration?: boolean
  onCalibration?: (on: boolean) => void
  /** Where it stands — METRES from the room's min corner (contract v6 Nr. 2).
   *  Pure UI state, never persisted. */
  calibrationAt?: [number, number]
  onCalibrationAt?: (at: [number, number]) => void
  /** Size of the room in metres — the dials' range, since the position is a
   *  length now and not a ratio. */
  roomSizeM?: [number, number]
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const enc = `${encodeURIComponent(locationId)}/rooms/${encodeURIComponent(roomId)}`
  const [models, setModels] = useState<StoredModel[]>([])
  const [loaded, setLoaded] = useState(false)
  // The file being edited: a generation that ends meanwhile makes another one active, the unsaved values stay with theirs.
  const [pinned, setPinned] = useState('')
  const [waterOpen, setWaterOpen] = useState(false)
  const [surface, setSurface] = useState<SurfaceStatus | null>(null)
  const model = models.find((m) => m.filename === pinned) || models.find((m) => m.active) || models[0] || null
  const file = model?.filename || ''
  const waterUrl = `/world/locations/${enc}/model3d/water`
  const waterController = useModelWater(file ? waterUrl : '', JSON.stringify(model?.rotation) || '', undefined, undefined, waterUrl, file)
  const { water, scale } = waterController

  // How the model stands and its water are ONE stored state: shown one after the other, the first answer would put the
  // old values of the second back into a form that was just saved. A reload that fails changes nothing.
  const readWater = useRef(waterController.read)
  readWater.current = waterController.read
  const latest = useRef(0)
  const reload = useCallback(async () => {
    const request = ++latest.current
    try {
      const d = await apiGet<{ models?: StoredModel[]; meta?: { surface_status?: SurfaceStatus } }>(
        `/world/locations/${enc}/model3d/status`)
      if (request !== latest.current) return
      const showWater = file && d.models?.some((m) => m.filename === file) ? await readWater.current() : null
      if (request !== latest.current) return
      setModels(d.models || [])
      setSurface(d.meta?.surface_status || null)
      showWater?.()
    } catch (e) {
      if (request === latest.current) toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
    if (request === latest.current) setLoaded(true)
  }, [enc, file, t, toast])
  const dropReload = useCallback(() => { latest.current++ }, [])
  const reloadRef = useRef(reload)
  reloadRef.current = reload

  const stored = useMemo((): AdjustDraft => ({ ...placementOf(model, true), ...waterFields(water) }), [model, water])
  const record = useRecordDraft<AdjustDraft>({
    id: `${enc}/${file}`, stored,
    // The water first: it was found on the model as it stands, and a new rotation makes it stale.
    save: async (changed) => {
      const areas = waterChanges(changed)
      const placement = placementChanges(changed)
      if (areas.length) {
        await apiPatch(`${waterUrl}?file=${encodeURIComponent(file)}`, { regions: areas })
      }
      if (!placement) return {}
      try {
        return await savePlacement(enc, file, placement)
          ? { message: t('Saved · the walking surface is baked again in the background') } : {}
      } catch (e) {
        if (!areas.length) throw e
        return { failed: Object.keys(placement) as (keyof AdjustDraft)[], message: t('Error') + ': ' + (e as Error).message }
      }
    },
  })
  const { draft, set, dirty, saving, discard } = record
  // Turned elsewhere, the model has its water found again: until then no area is gone.
  useDropGoneFields(draft, stored, set, () =>
    toast(t('A water area you changed is no longer found on the model. Its unsaved changes were dropped, all others stand.'), 'error'),
    !waterController.settled)
  const regions = useMemo(() => draftRegions(water, draft, scale), [water, draft, scale])
  const turning = AXES.some((axis) => (draft.rotation[axis] ?? 0) !== (stored.rotation[axis] ?? 0))
  const wet = Object.keys(draft).some((key) => key.startsWith('water:')
    && !sameValue(draft[key as keyof WaterFields], stored[key as keyof WaterFields]))
  const bakes = !!model?.active && bakesSurface(stored, draft)
  const change = (patch: Partial<AdjustDraft>) => { setPinned(file); set(patch) }
  const drop = () => { discard(); setPinned('') }
  const save = () => {
    void record.save().then((ok) => {
      if (ok) setPinned('')
      // The listener below reads the stored state again.
      notifyModel3dChanged({ locationId, roomId })
    })
  }

  useEffect(() => { onDirty(roomId, dirty) }, [roomId, dirty, onDirty])
  useEffect(() => () => onDirty(roomId, false), [roomId, onDirty])
  const show = useCallback((changes: Partial<PlacementDraft> | null) => onPlacement(roomId, changes), [roomId, onPlacement])
  // The preview shows the active file.
  useShownPlacement(stored, draft, model?.active ? show : undefined)

  useEffect(() => {
    setLoaded(false)
    setModels([])
    setSurface(null)
    void reloadRef.current()
    return dropReload
  }, [enc, dropReload])

  // A model that appears while this strip is open (a generation finishing in
  // the room editor) has to reach it — otherwise the model renders and its
  // dials stay hidden until the page is reloaded.
  useEffect(() => {
    const onChanged = (e: Event) => {
      const det = (e as CustomEvent).detail as Model3dChange
      if (det.locationId === locationId && (!det.roomId || det.roomId === roomId)) void reloadRef.current()
    }
    window.addEventListener('anima-model3d-changed', onChanged)
    return () => window.removeEventListener('anima-model3d-changed', onChanged)
  }, [locationId, roomId])

  // The walkable surface is baked in the background (Blender), so the answer
  // is only "queued" — the status line tells the truth again on the next
  // reload of this strip.
  const bakeSurface = useCallback(async () => {
    try {
      await apiPost(`/world/locations/${enc}/model3d/surface`, {})
      toast(t('Baking the surface — this runs in the background.'))
      notifyModel3dChanged({ locationId, roomId })
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [locationId, enc, roomId, t, toast])

  const surfaceLabel = surface?.state === 'baked'
    ? t('baked {cols}×{rows} @ {step} m')
      .replace('{cols}', String(surface.cols ?? '?'))
      .replace('{rows}', String(surface.rows ?? '?'))
      .replace('{step}', String(surface.step ?? '?'))
    : surface?.state === 'stale'
      ? t('stale (model or fix changed)')
      : t('missing')

  if (!slot) {
    return dirty ? (
      <div className="ga-inline-toolbar">
        <span>{t('3D room model')}: <strong>{roomName}</strong></span>
        <DetailToolbar inline dirty saveKind={bakes ? 'blender' : undefined} saving={saving} onSave={save} onDiscard={drop} />
      </div>
    ) : null
  }
  if (!loaded) return null
  // Neutral, not a nag (E5 inventory 1a): a room diorama is optional polish.
  // The room renders from its floor plan and its props without one, so the
  // empty state states a fact instead of asking for a generation.
  if (!model) {
    return createPortal(
      <span className="ga-hint">
        {t('{name}: no room diorama (optional).').replace('{name}', roomName)}
      </span>, slot)
  }

  return createPortal(
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <span className="ga-hint" style={{ fontWeight: 600 }}>{roomName}:</span>
      <ModelPlacementEditor room bakes={bakes} record={{ draft, set: change, dirty, saving, discard: drop }} onSave={save}
        rotationRests={wet ? t('Save or discard the water changes first — a turned model needs its water detected again.') : ''}>
      {/* The lattice a figure's feet are put on — baked from the mesh, so it
          is a state to read, not a value to dial. */}
      <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center', fontSize: '0.82em' }}>
        {t('Walkable surface')}
        <span className="ga-muted">{surfaceLabel}</span>
        <button
          type="button"
          className="ga-btn ga-btn-sm"
          disabled={dirty}
          onClick={() => { void bakeSurface() }}
          title={dirty ? t('Save or discard your edits first')
            : t('Bake the surface figures walk on — runs Blender in the background')}
        >
          {t('Bake surface')}
        </button>
      </span>
      {onCalibration ? (
        <button
          type="button"
          className={`ga-btn ga-btn-sm${calibration ? ' ga-btn-primary' : ''}`}
          onClick={() => onCalibration(!calibration)}
          title={t('Calibration figure: puts a FIXED 1.70 m person into this room in the 3D preview. Dial "Room width (m)" until the furniture fits the figure, and the walkable floor height until it stands on the visible floor. Move it with the X/Y dials or by clicking into the room on the 2D plan; the spot is not saved.')}
        >
          🧍
        </button>
      ) : null}
      {/* Where the figure stands — METRES from the room's min corner (v6
          Nr. 2). The click into the 2D plan stays, but it misses whenever a
          prop, a marker or an opening sits under the cursor — these always
          work. */}
      {calibration && onCalibrationAt ? (
        ([['x', 0] as const, ['y', 1] as const]).map(([axis, idx]) => {
          const span = roomSizeM?.[idx] || 0
          const mid = span / 2
          const cur = calibrationAt || [mid, roomSizeM ? roomSizeM[1] / 2 : 0]
          const set = (v: number) => onCalibrationAt(
            idx === 0 ? [v, cur[1]] : [cur[0], v])
          return (
            <SliderInput
              key={axis}
              label={axis.toUpperCase()}
              ariaLabel={t('Calibration figure position')}
              title={t('Position of the calibration figure in the room, in metres from its north-west corner.')}
              min={0}
              max={span || 10}
              step={0.01}
              value={cur[idx]}
              onChange={set}
              unit="m"
              sliderWidth={90}
              inputWidth={66}
              style={{ gap: 4 }}
            />
          )
        })
      ) : null}
      </ModelPlacementEditor>
      <details style={{ width: '100%' }} onToggle={e => setWaterOpen(e.currentTarget.open)}>
        <summary>{t('Water')}</summary>
        <WaterPanel controller={waterController} edit={{
          regions, unsaved: dirty, change: (id, values) => change(waterEdit(id, values)),
          // Only the active model is baked after the save, and its water is found again with that.
          rests: !turning ? '' : model.active
            ? t('The water rests until the new rotation is saved or discarded. After the save it is detected again in the background.')
            : t('The water rests until the new rotation is saved or discarded; then detect it again.'),
        }} />
        {waterOpen && <Model3DViewer url={`/world/locations/${enc}/model3d/files/${encodeURIComponent(model.filename)}`}
          format="glb" rotation={turnOf(draft)} height={320}
          waterRegions={water && !turning ? { ...water, regions } : null} picking={!!waterController.shape}
          onPickModelPoint={waterController.shape ? waterController.pick : undefined} />}
      </details>
    </div>, slot)
}
