/**
 * BuildingModelPanel — the 3D models of a location (building, AV3D-9) or of a
 * room (roomId set, AV3D-2), embedded in the respective editor tab (no modal).
 * Owns status/poll, generate (backend picker), upload and the placement of
 * the shown model file (`ModelPlacementEditor`): a draft with its own Save,
 * which the viewer shows before it is stored. Like the image gallery, SEVERAL models can be
 * stored — the list below the viewer previews any of them, "Select" makes one
 * the ACTIVE model the 3D clients get; generation/upload auto-select their
 * new model. For buildings the viewer shows the world tile (a plain ground
 * square) with the model's declared real width (contract v6 Nr. 3 —
 * the plot-share dial map3d.size is gone) and NO placement yaw (v6 Nr. 10 —
 * the orientation fix is the only turn a building mesh has).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { announceWrite, apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import {
  MeshBackendDialog,
  type MeshBackend, type MeshGenerateOpts, type MeshView, type MeshViewChoice,
} from '../../components/MeshBackendDialog'
import {
  BuildDistanceMeshButton, DEFAULT_MODEL_TIER, ModelGalleryRow, NoModelRow,
  TierPicker, TierSummary,
  type BlenderStatus, type GalleryModel, type ModelTier,
} from '../../components/ModelGallery'
import { Model3DViewer } from '../characters/Model3DViewer'
import { useRecordDraft } from '../../lib/useDraft'
import { ModelPlacementEditor } from './ModelPlacementEditor'
import {
  bakesSurface, placementChanges, placementOf, savePlacement, turnOf, useShownPlacement, type PlacedModel, type PlacementDraft,
} from './modelPlacement'
import { notifyModel3dChanged } from './topDownSnapshot'
import type { GalleryResponse, Map3D, ScenePayload } from './worldTypes'
import { useActiveMeasure } from './measureKit'
import { HullBuilder, type HullStarted } from './HullBuilder'
import { guardedInterval, pollGoesOn } from '../../lib/guardedPoll'

/** A stored file with its placement; an undeclared building width falls back to the location's own. */
export interface ModelEntry extends GalleryModel, PlacedModel {}

export interface BuildingModelStatus {
  exists?: boolean
  pending?: boolean
  models?: ModelEntry[]
  backends?: MeshBackend[]
  /** mesh→mesh aliases (category mesh2mesh) — the "Create low variant"
   *  action. Empty = none configured, the action stays disabled. */
  shrink_backends?: MeshBackend[]
  default?: string
  /** The admin explicitly chose "no model" — distinct from "no files". */
  none_selected?: boolean
  /** The resolution tiers the subject actually has — a missing one is what
   *  the header badge reports. */
  tiers?: string[]
  /** Blender refinement state — the gate for the CPU distance-mesh action. */
  blender?: BlenderStatus
}

// The plot-share dial (map3d.size, ]0, 1] of the extent) is GONE with
// contract v6 Nr. 3: a model scales through its declared real width in
// metres, and an undeclared one fills the location's own width — which is
// exactly what size = 1 used to produce.

interface BuildingModelPanelProps {
  locationId: string
  /** When set, the panel manages the ROOM models (AV3D-2) instead of the
   *  building: room routes, no map placement (a room's position comes from
   *  its floor-plan layout). */
  roomId?: string
  /** Draft map3d — the panel READS the tile rotation to show the model the way
   *  the world will (the dial itself lives in the location's placement block). */
  map3d?: Map3D
  /** The server-composed scene of the current draft — the panel renders the
   *  building's placement spec out of it instead of computing its own. That
   *  is what makes the walk-height dial visible here: it moves `bottom_y`. */
  scene?: ScenePayload | null
  /** Tells the owner which stored model is previewed ('' = the active one)
   *  so the scene recipe is computed for that file. */
  onPreviewFileChange?: (filename: string) => void
  /** The unsaved placement of the shown file, for the owner's scene preview; null = nothing is unsaved. */
  onPlacement?: (changes: Partial<PlacementDraft> | null) => void
  /** Hands the "Generate 3D model" action to the owner, which renders the
   *  button where the source images are (`GenerateModelButton` in the
   *  gallery's action row). When set, the panel renders NO generate button
   *  of its own — the action exists once, the button exists once. `null`
   *  on unmount. */
  onGenerateAction?: (action: GenerateModelAction | null) => void
  /** A hull build was started: it may have changed the stored place. */
  onHullStarted?: (answer: HullStarted) => void
}

/** The panel's generate action as the owner receives it: open the mesh
 *  backend dialog; `pending` while a generation runs (the button disables). */
export interface GenerateModelAction {
  open: () => void
  pending: boolean
}

/** THE "Generate 3D model" button — label, icon, tooltip and disabled state
 *  in one place, whether the panel renders it (room editor) or the owner
 *  places it next to the source images (location editor, 3D-world tab). */
export function GenerateModelButton({ action, roomId = '' }: {
  action: GenerateModelAction
  roomId?: string
}) {
  const { t } = useI18n()
  return (
    <button
      className="ga-btn ga-btn-sm"
      disabled={action.pending}
      onClick={() => { action.open() }}
      title={roomId
        ? t('Mesh the room’s model source images (front, plus back/left/right when present) into a 3D room model.')
        : t('Mesh the building images (front, plus back/left/right when present) into the 3D building model.')}
    >
      🧊 {t('Generate 3D model')}
    </button>
  )
}

export function BuildingModelPanel({
  locationId,
  roomId = '',
  map3d,
  scene,
  onPreviewFileChange,
  onPlacement,
  onGenerateAction,
  onHullStarted,
}: BuildingModelPanelProps) {
  const { t } = useI18n()
  const { toast } = useToast()
  const buildingSpec = roomId ? null
    : (scene?.models || []).find((m) => m.role === 'building') || null
  // Which metre dial is being edited — drives the reference sizes in the
  // viewer (a number in real metres is guesswork without them).
  const { measure, bind: bindMeasure } = useActiveMeasure()
  const encLoc = encodeURIComponent(locationId)
  // Admin API base switches between building and room routes.
  const enc = roomId
    ? `${encLoc}/rooms/${encodeURIComponent(roomId)}`
    : encLoc
  const label = roomId ? t('3D room model') : t('3D building model')
  const [model3d, setModel3d] = useState<BuildingModelStatus | null>(null)
  // Which stored model the viewer shows ('' = follow the active one).
  const [preview, setPreview] = useState('')
  /** Stops the running poll; null while none runs. */
  const pollRef = useRef<(() => void) | null>(null)

  const load = useCallback(async () => {
    try {
      const d = await apiGet<BuildingModelStatus>(`/world/locations/${enc}/model3d/status`)
      setModel3d(d)
      return d
    } catch {
      return null   // what is shown stays; the poll asks again
    }
  }, [enc])

  // Poll while the backend reports a running generation — the pending state is
  // derived from the polled status, never a local never-reset flag. Meshing
  // takes minutes and may queue behind other jobs, so there is NO give-up —
  // after ~2 min the poll merely slows down; the interval dies with the
  // component / on location switch.
  const startPoll = useCallback(() => {
    pollRef.current?.()
    let n = 0
    const tick = async () => {
      n += 1
      const poll = pollRef.current
      const d = await load()
      if (pollRef.current !== poll) return   // stopped or started anew meanwhile
      if (!pollGoesOn(d, (a) => !!a.pending)) {
        pollRef.current?.()
        pollRef.current = null
        // A generation just finished. Only this panel knew — the adjust
        // strip, the floor-plan preview and the scene payload kept their
        // stale "no model yet" state until a full reload (user finding
        // 2026-07-28: it is shown, but nothing can be set).
        notifyModel3dChanged({ locationId, roomId })
        return
      }
      if (n === 40) {
        pollRef.current?.()
        pollRef.current = guardedInterval(tick, 15000)
      }
    }
    pollRef.current = guardedInterval(tick, 3000)
  }, [load, locationId, roomId])

  useEffect(() => {
    let gone = false
    setPreview('')
    setModel3d(null)
    load().then((d) => {
      if (!gone && pollGoesOn(d, (a) => !!a.pending)) startPoll()
    })
    return () => {
      gone = true
      pollRef.current?.()
      pollRef.current = null
    }
  }, [load, startPoll])

  const models = model3d?.models || []
  const noneSelected = !!model3d?.none_selected
  const current = models.find((m) => m.filename === preview)
    || models.find((m) => m.active)
    || models[0]
  // A previewed NON-active model needs its own scene spec (its sidecar is
  // what the dials write to); previewing the active one = default.
  const previewedNonActive = current && !current.active ? current.filename : ''
  useEffect(() => { onPreviewFileChange?.(previewedNonActive) },
            [previewedNonActive, onPreviewFileChange])

  // How the shown file stands. An edit pins the file: a generation that ends meanwhile makes another one active, and the
  // panel must not walk away from the unsaved values.
  const shownFile = current?.filename || ''
  const stored = useMemo(() => placementOf(current, !!roomId), [current, roomId])
  const record = useRecordDraft<PlacementDraft>({
    id: `${enc}/${shownFile}`, stored,
    save: async (changed) => {
      const changes = placementChanges(changed)
      if (changes && await savePlacement(enc, shownFile, changes)) {
        return { message: t('Saved · the walking surface is baked again in the background') }
      }
      return {}
    },
  })
  const { draft: placed, set: setPlaced, dirty, discard } = record
  useShownPlacement(stored, placed, onPlacement)
  const follow = () => { if (current?.active) setPreview('') }
  const editor = {
    ...record,
    set: (patch: Partial<PlacementDraft>) => { setPreview(shownFile); setPlaced(patch) },
    discard: () => { discard(); follow() },
  }
  const savePlaced = () => {
    void record.save().then(async (ok) => {
      if (!ok) return
      await load()
      follow()
      notifyModel3dChanged({ locationId, roomId })
    })
  }
  /** A new model was asked for: show it when it is there, unless an edit holds the panel. */
  const showNewest = useCallback(() => { if (!dirty) setPreview('') }, [dirty])

  // The central "Generate 3D model" dialog (design 2026-09-02): opened from
  // the panel head, fed with the gallery's building-view images of THIS
  // scope (location = images without a room, room = its own), newest first.
  const [genViews, setGenViews] = useState<MeshViewChoice[] | null>(null)
  const openGenerate = useCallback(async () => {
    try {
      // `encLoc`, not `enc`: the gallery is the LOCATION's (enc carries the
      // room path for a room panel); the room filter is applied below.
      const g = await apiGet<GalleryResponse>(`/world/locations/${encLoc}/gallery`)
      const types = g.image_types || {}
      const rooms = g.image_rooms || {}
      const inScope = (f: string) => (roomId ? rooms[f] === roomId : !rooms[f])
      const forView = (view: MeshView) => (g.images || [])
        .filter((f) => types[f] === `building-${view}` && inScope(f))
        .map((f) => ({ value: f, label: f }))
      setGenViews([
        { view: 'front', options: forView('front'), required: true },
        { view: 'back', options: forView('back') },
        { view: 'left', options: forView('left') },
        { view: 'right', options: forView('right') },
      ])
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [encLoc, roomId, t, toast])

  // Fire the generation: the front view is the source image, the other picked
  // views ride along as `view_images`.
  const generate = useCallback(
    (backend: string, opts?: MeshGenerateOpts) => {
      const views = opts?.views || {}
      const src = views.front
      setGenViews(null)
      if (!src) return
      // Everything but the front rides along as `view_images`.
      const extra: Partial<Record<MeshView, string>> = {}
      for (const [view, file] of Object.entries(views)) {
        if (view !== 'front' && file) extra[view as MeshView] = file
      }
      void apiPost<{ status?: string }>(`/world/locations/${enc}/model3d/generate`,
        { source_image: src, backend,
          ...(Object.keys(extra).length ? { view_images: extra } : {}),
          ...(opts?.face_num ? { face_num: opts.face_num } : {}),
          ...(opts?.texture_size ? { texture_size: opts.texture_size } : {}),
          ...(opts?.lod_faces !== undefined ? { lod_faces: opts.lod_faces } : {}),
          ...(opts?.tier ? { tier: opts.tier } : {}) })
        .then((d) => {
          // already_running = double-click guard for the SAME image with the
          // SAME backend and tier; other images — and the same image through
          // another backend — queue up on the backend channel.
          toast(d?.status === 'already_running'
            ? t('This image is already being meshed with this backend — the model appears when it finishes.')
            : t('Generating the 3D model…'))
          showNewest()
          startPoll()
        })
        .catch((e) => { toast(t('Error') + ': ' + (e as Error).message, 'error') })
    },
    [enc, showNewest, startPoll, t, toast],
  )

  // Stored file waiting in the low-variant dialog (mesh→mesh reduction of
  // THAT file — not a fresh generation, so it has its own dialog instance and
  // its own backend list).
  const [shrinkFile, setShrinkFile] = useState<string | null>(null)
  const shrinkBackends = model3d?.shrink_backends || []
  const shrink = useCallback((backend: string, opts?: MeshGenerateOpts) => {
    const file = shrinkFile
    setShrinkFile(null)
    if (!file) return
    void apiPost<{ status?: string }>(`/world/locations/${enc}/model3d/shrink`,
      { file, backend,
        ...(opts?.face_num ? { face_num: opts.face_num } : {}),
        ...(opts?.texture_size ? { texture_size: opts.texture_size } : {}) })
      .then((d) => {
        toast(d?.status === 'already_running'
          ? t('This model is already being reduced.')
          : t('Creating the low variant…'))
        startPoll()
      })
      .catch((e) => { toast(t('Error') + ': ' + (e as Error).message, 'error') })
  }, [shrinkFile, enc, startPoll, t, toast])

  // Make a stored model the active one of a resolution tier (what the 3D
  // clients get for that tier).
  const select = useCallback(async (filename: string,
                                    tier: ModelTier = DEFAULT_MODEL_TIER) => {
    try {
      await apiPost(`/world/locations/${enc}/model3d/select`, { file: filename, tier })
      await load()
      notifyModel3dChanged({ locationId, roomId })
      toast(t('Active model set'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [enc, load, locationId, roomId, t, toast])

  const deleteModel = useCallback(async (filename: string) => {
    try {
      await apiDelete(`/world/locations/${enc}/model3d?file=${encodeURIComponent(filename)}`)
      if (preview === filename) setPreview('')
      await load()
      notifyModel3dChanged({ locationId, roomId })
      toast(t('Deleted'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [enc, preview, load, locationId, roomId, t, toast])

  // Upload a GLB as a NEW model of the chosen tier (validated; surface 422
  // reasons).
  const uploadRef = useRef<HTMLInputElement>(null)
  const [uploadTier, setUploadTier] = useState<ModelTier>(DEFAULT_MODEL_TIER)
  const upload = useCallback(async (file: File) => {
    if (!file) return
    try {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('tier', uploadTier)
      const res = await fetch(`/world/locations/${enc}/model3d/upload`, {
        method: 'POST', body: fd, credentials: 'same-origin',
      })
      const body = await res.json().catch(() => null)
      if (!res.ok) {
        const errs: string[] = Array.isArray(body?.detail?.errors) ? body.detail.errors : []
        throw new Error(errs.length ? errs.join(' · ') : (body?.detail?.toString?.() || `HTTP ${res.status}`))
      }
      announceWrite(`/world/locations/${enc}`)
      showNewest()
      await load()
      notifyModel3dChanged({ locationId, roomId })
      toast(t('Saved'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [enc, load, locationId, roomId, showNewest, uploadTier, t, toast])

  // What an UNDECLARED building width falls back to: the location's own
  // width — the boundary's bounding box (scene.extent_m = plan_width_m).
  const boundaryWidthM = scene?.extent_m || map3d?.plan_width_m || 0

  // The generate action either goes up to the owner (who places the button
  // next to the source images) or stays here as the panel's own button —
  // never both. `openGenerate` is a stable callback, so the effect only
  // re-registers when the pending state flips.
  const pending = !!model3d?.pending
  const generateExternal = !!onGenerateAction
  const openGenerateSync = useCallback(() => { void openGenerate() }, [openGenerate])
  useEffect(() => {
    if (!onGenerateAction) return
    onGenerateAction({ open: openGenerateSync, pending })
    return () => { onGenerateAction(null) }
  }, [onGenerateAction, openGenerateSync, pending])
  const generateButton = generateExternal ? null : (
    <GenerateModelButton action={{ open: openGenerateSync, pending }} roomId={roomId} />
  )

  const uploadButton = (
    <>
      <button
        className="ga-btn ga-btn-sm"
        onClick={() => uploadRef.current?.click()}
        title={roomId
          ? t('Upload a GLB as this room’s 3D model.')
          : t('Upload a GLB as the location’s 3D building model.')}
      >
        ⬆ {t('Upload model')}
      </button>
      <TierPicker value={uploadTier} onChange={setUploadTier} />
      <input
        ref={uploadRef}
        type="file"
        accept=".glb"
        style={{ display: 'none' }}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = '' }}
      />
    </>
  )

  // Build the location's hull locally from its floor plan.
  const blenderTools = roomId ? null : (
    <HullBuilder
      apiBase={enc}
      blender={model3d?.blender}
      pending={!!model3d?.pending}
      onStarted={(answer) => { startPoll(); onHullStarted?.(answer) }}
    />
  )

  const picker = (
    <MeshBackendDialog
      open={genViews !== null}
      title={roomId ? t('Generate 3D room model') : t('Generate 3D building model')}
      backends={model3d?.backends || []}
      views={genViews || undefined}
      defaultBackend={
        model3d?.default
          || ((model3d?.backends || []).length === 1 ? (model3d?.backends || [])[0].name : '')
      }
      showTier
      onGenerate={generate}
      onClose={() => setGenViews(null)}
    />
  )

  const shrinkPicker = (
    <MeshBackendDialog
      open={shrinkFile !== null}
      title={t('Create low variant')}
      hint={t('The stored mesh itself is reduced (mesh→mesh) — no new generation, no source image. The result becomes this gallery’s “low” model.')}
      backends={shrinkBackends}
      defaultBackend={shrinkBackends.length === 1 ? shrinkBackends[0].name : ''}
      defaultTextureSize={1024}
      generateLabel={t('Create')}
      onGenerate={shrink}
      onClose={() => setShrinkFile(null)}
    />
  )

  if (!current) {
    return (
      <div className="ga-form" style={{ gap: 6 }}>
        {picker}
        {shrinkPicker}
        <div className="ga-form-section-label">{label}</div>
        {model3d?.pending ? (
          <span className="ga-hint">{t('Generating the 3D model — this takes a few minutes.')}</span>
        ) : (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            {/* Neutral, not a nag (E5 inventory 1a): a 3D model is optional
                polish, not a missing step. A location renders from its scene
                recipe and its props without one — the lake is the proof. The
                two ways to get one are still named, as an offer. */}
            <span className="ga-hint">
              {roomId
                ? t('No room model (optional). A room renders from its floor plan and its props; a diorama is polish — generate one from this room’s gallery images or upload a GLB.')
                : generateExternal
                  ? t('No building model (optional). The location renders from its outline and its props; a model is polish — mesh one via “Generate 3D model” under “Building images” or upload a GLB.')
                  : t('No building model (optional). The location renders from its outline and its props; a model is polish — generate one from the building images below or upload a GLB.')}
            </span>
            {generateButton}
            {uploadButton}
          </div>
        )}
        {model3d?.pending ? null : blenderTools}
      </div>
    )
  }

  return (
    <div className="ga-form" style={{ gap: 6 }}>
      {picker}
      {shrinkPicker}
      <div className="ga-form-section-label">{label}</div>
      {model3d?.pending ? (
        <span className="ga-hint">{t('Generating a new model — the current one stays until it is done.')}</span>
      ) : null}
      <Model3DViewer
        url={`/world/locations/${enc}/model3d/files/${encodeURIComponent(current.filename)}?v=${encodeURIComponent(current.created_at || '')}`}
        format={current.format || 'glb'}
        height={380}
        rotation={turnOf(placed)}
        offsetY={placed.offset_y || 0}
        offsetX={placed.offset_x || 0}
        offsetZ={placed.offset_z || 0}
        placement={roomId
          // Rooms get a neutral ground plate as the zero level — without it
          // the height offset has no visible reference (the model just
          // floats centred). The real placement comes from the floor plan.
          ? { yawDeg: 0, size: 0.9, extentM: 10 }
          // Buildings render their SCENE SPEC: same square, same numbers as
          // the floor-plan preview, and the walk-height dial visibly moves
          // the model against the square (which is level 0).
          : { extentM: scene?.extent_m || map3d?.plan_width_m || 10,
            // No yaw of its own any more (v6 Nr. 10): the SPEC carries it,
            // and for a building that is constant 0 — the mesh is turned by
            // its orientation fix, the location by its anchor pin. The
            // viewer reads `spec.yaw_deg` wherever a spec is given anyway.
            spec: buildingSpec, yawDeg: 0,
            measure, k: scene?.k, planWidthM: map3d?.plan_width_m,
            storeyWorld: scene?.storey_m,
            storeyRealM: map3d?.storey_height_m || 3,
            figureHeightWorld: scene?.figures?.base_height_m_world }}
      />

      <ModelPlacementEditor record={editor} onSave={savePlaced} room={!!roomId}
        bakes={!!roomId && !!current?.active && bakesSurface(stored, editor.draft)} area={!!map3d?.area_model}
        fallbackWidthM={roomId ? 0 : boundaryWidthM} bindMeasure={roomId ? undefined : bindMeasure} />

      {/* "Rotation on tile (°)" used to stand here, then moved to the
          location's own placement block — and is GONE altogether with v6
          Nr. 10: it turned the mesh around the very axis the orientation fix
          above already turns. One axis, one dial.

          The former "Size (fraction of the extent)" dial is gone as well
          (v6 Nr. 3): a model states its real width in metres up in the model
          row, like every other model in the contract. An AREA location said
          so already — its model IS the place and fills the whole extent. */}
      {!roomId && map3d?.area_model ? (
        <span className="ga-hint" style={{ fontSize: '0.82em' }}>
          {t('Area location: the model IS the ground — the height offset does not apply. Set the extent on the floor plan, the model width and the walk height above.')}
        </span>
      ) : null}

      {/* Stored models — like the image gallery: click previews, the tier
          buttons make a file the model the 3D clients get for that tier. */}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <TierSummary tiers={model3d?.tiers} />
        {/* The CPU way to the missing low mesh — no backend, no queue, and
            the only one that works without a mesh→mesh alias. The endpoint
            follows `enc`, so this one button covers building AND room. */}
        {(model3d?.tiers || []).includes('full') ? (
          <BuildDistanceMeshButton
            url={`/world/locations/${enc}/model3d/lod`}
            hasLow={(model3d?.tiers || []).includes('low')}
            blender={model3d?.blender}
            disabled={!!model3d?.pending}
            onDone={async () => {
              await load()
              notifyModel3dChanged({ locationId, roomId })
            }}
          />
        ) : null}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        {models.length > 0 ? (
          <NoModelRow noneSelected={noneSelected} onSelect={() => { void select('') }} />
        ) : null}
        {models.map((m) => (
          <ModelGalleryRow
            key={m.filename}
            model={m}
            shown={m.filename === current.filename}
            onPreview={() => { if (m.filename !== shownFile) record.guard(() => setPreview(m.filename)) }}
            onSelect={(tier) => { void select(m.filename, tier) }}
            onDelete={() => { void deleteModel(m.filename) }}
            onShrink={() => setShrinkFile(m.filename)}
            shrinkAvailable={shrinkBackends.length > 0}
            shrinkPending={!!model3d?.pending}
          />
        ))}
      </div>

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        {generateButton}
        {uploadButton}
        <span className="ga-hint">
          {generateExternal
            ? t('“Generate 3D model” under “Building images” meshes the building views again — new ones become the active model of their target tier.')
            : t('“Generate 3D model” meshes the building views again — new ones become the active model of their target tier.')}
        </span>
      </div>
      {blenderTools}
      {record.dialog}
    </div>
  )
}
