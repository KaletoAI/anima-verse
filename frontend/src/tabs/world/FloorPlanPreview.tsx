/**
 * FloorPlanPreview — live 3D preview of the room layout (AV3D-2), shown next
 * to the floor-plan editor. Since v4 it is CONSUMER No. 1 of the server's
 * scene recipe (shared/schnittstellen-3d.md part B): the current editor
 * draft goes to POST /play/scene-preview and what comes back is rendered as
 * it is — plates, walls, extras, model placement specs, figures and markers,
 * all in world metres around the tile centre.
 *
 * That means: NO geometry decision lives here any more. Wall thickness, door
 * gaps, fit factors, storey heights, figure scale and the colour vocabulary
 * all come from the payload; this file only builds boxes, extruded polygons
 * and meshes from it. Anything that stays is view state — camera, toggles,
 * level solo, culling, labels, texture tiling, clip retargeting.
 *
 * Two compare switches: "Real room models" swaps the level boxes for the
 * rooms' ACTIVE models (rooms without one keep their box), "Building model
 * overlay" ghosts the location's building model over the plan. Models are
 * fetched once and cached; the three.js scene itself is created once and its
 * CONTENT is rebuilt from each new server recipe. three.js is imported
 * dynamically — it stays in the shared chunk.
 *
 * WHAT THIS PREVIEW IS FOR: seeing whether things stand right (user ruling
 * 2026-11-08). So it is deliberately plain and cheap — no mirror pass, no
 * water animation, no playing clips (each figure is posed once), no shadows,
 * pixel ratio 1, and frames are drawn ON DEMAND (camera motion, a rebuild, a
 * texture landing, a resize), never while the canvas is out of view or the
 * tab is hidden. Geometry and placement stay exactly what the payload says.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { AnimationClip, Group, Material, Mesh, Object3D, Sprite, SpriteMaterial,
  Texture } from 'three'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { applyCutouts, buildExtra, buildPlaceholder, buildPlate, buildPropWater, buildWall,
  anchorFigureBind, clipHipsDrop, figureRootY, hipsTrackMedian, clipHeightOffsetM,
  pairPoints, pairYaw,
  applyClipOutline, applyDepthCut, applySlotMaterials,
  disposeClipMaterials, disposeCutMaterials,
  pickModelVariant, placeModelSpec, plateTargets,
  SpecVerifier, flatGround, storeyGroundLift,
  VERIFY_EPS, surfaceMaterial, wallLength,
  wallTargets } from '@anima/scene-render'
import type { CutoutHandle, SceneSlotValues, SurfaceMaterialSpec,
  SurfacePbrMaps, SurfacePbrMode, VerifyRow, ClipHeightOffsetsCm } from '@anima/scene-render'
import { fmtM, levelOutline } from './planGeometry'
import type { Map3D, Room, SceneModelSpec, ScenePayload, ScenePlate } from './worldTypes'
import type { Model3dChange } from './topDownSnapshot'
import { hasRect, readMapWater } from './worldTypes'
import { buildMeasureAids, disposeAids, useActiveMeasure,
  type MeasureKey } from './measureKit'
import { previewEntry, usePoseCatalog } from './placeTypes'
import { standHipsRef } from '../characters/Model3DViewer'
import { Loading } from '@anima/player-ui'

// The reference square is the preview's stage — ground plate, ruler position
// and camera framing. Its WORLD size is a per-location dial and arrives in
// the payload (`extent_m`); this is only the value before the first response.
// It used to be a hardcoded 8 while the model filled 10 × 0.92 × size, which
// is exactly why plan and model could not line up (2026-07-28).
const DEFAULT_EXTENT_M = 10
const DEFAULT_STOREY_REAL_M = 3
// Preview AIDS — deliberately NOT part of the scene style (which covers
// walls, floors, glass and the room palette): these paint things only the
// admin preview shows. Elevator colours come from the payload's style block.
const AID = {
  marker: 0x3fb950,
  markerLabel: '#7ee2a0',
  placeholder: 0xd29922,
  figure: 0x8b949e,
  ruler: 0xc9d1d9,
}

/** The slot map WITHOUT its `mirror` presets. A mirror pane costs a second
 *  render of the whole scene, and this preview judges placement, not looks —
 *  so the pane keeps the material it was modelled with (a plain flat surface).
 *  The test is `slotFill`'s own: a non-blank image wins over any preset, so
 *  only a value with no picture and the preset `mirror` goes. Pictures and
 *  `glass` stay — they are cheap and say which surface is which. */
const withoutMirrors = (slots: SceneSlotValues | undefined): SceneSlotValues | undefined => {
  if (!slots) return slots
  const out: SceneSlotValues = {}
  for (const [name, v] of Object.entries(slots)) {
    if (v && !(v.image || '').trim()
        && (v.preset || '').trim().toLowerCase() === 'mirror') continue
    out[name] = v
  }
  return out
}

/** A picture loaded for a texture slot, kept across rebuilds (keyed by URL):
 *  a rebuild used to re-download, re-decode and re-upload every picture.
 *  `waiters` are the slot materials still waiting to hear about a failure
 *  (null once the load settled); `failed` answers later rebuilds directly. */
interface SlotTexEntry { tex: Texture; failed: boolean; waiters: Array<() => void> | null }

/** Cached textures of one library surface kind (§ A9 R1/R2): `normal` and `orm`
 *  are non-null only when the entry declares `maps` and both downloaded. */
interface CachedSurfaceTex {
  tex: Texture | null
  normal: Texture | null
  orm: Texture | null
  ao: boolean
  sizeM: number
}

interface CachedModel {
  obj: Object3D
  rotation: { x?: number; y?: number; z?: number }
  /** Vertical placement offset in metres (negative sinks it). */
  offsetY: number
  /** Tile-plane shift in world metres (after the yaw): +x east, +z south —
   *  buildings only (rooms are positioned by their layout rect). */
  offsetX?: number
  offsetZ?: number
  /** Real-size anchor of a ROOM model (0 = undeclared): the real width of
   *  its largest side. Buildings have none — their size follows the
   *  location's extent × size. */
  widthM: number
  /** Prepared once on first overlay use: the model with its own textures on
   *  unlit, semi-transparent materials — visibly the building, still
   *  see-through. Scene inserts clones of this (shared materials). */
  ghost?: Object3D
}
type CacheEntry = CachedModel | 'loading' | 'missing'

interface FloorPlanPreviewProps {
  locationId: string
  rooms: Room[]
  /** map3d draft — outline/elevator (AV3D-12) are drawn from it. */
  map3d?: Map3D
  /** Storey height in REAL metres (map3d.storey_height_m) — empty = 3. */
  storeyHeightM?: number
  /** When set, the toolbar shows the storey-height field next to the metre
   *  scale (writes map3d.storey_height_m on the location draft). */
  onStoreyHeight?: (v: number | undefined) => void
  /** Which metre dial is being edited RIGHT NOW — decides which reference
   *  size the preview shows (measureKit). The preview owns the state for its
   *  own toolbar fields; a parent may override for fields it hosts itself. */
  measure?: MeasureKey
  /** The server-composed scene of the current draft (useScenePreview in the
   *  parent — the 2D editor reads the same response). null = not there yet
   *  or the composer failed; then there is nothing to render. */
  scene: ScenePayload | null
  sceneError?: string
  /** Calibration figure (§ B2a): the FIXED 1.70 m reference standing IN a
   *  room while its width_m / walk_y are dialed. ``at`` = METRES from the
   *  room's min corner (click on the 2D plan, contract v6 Nr. 2); absent =
   *  the diorama anchor. Pure UI state, never persisted. */
  calibration?: { roomId: string; at?: [number, number] } | null
  /** Pose the figures of a marker play, keyed by the payload's marker id
   *  (the ◀ ▶ cycler in the editor's marker strip). VIEW state only; an
   *  unlisted marker plays its place type's default pose. */
  previewPose?: Record<string, string>
  height?: number
}

// Stable default for the optional pose map — a fresh `{}` per render would
// re-run the rebuild effect every time.
const NO_PREVIEW_POSES: Record<string, string> = {}

export function FloorPlanPreview({ locationId, rooms, map3d, storeyHeightM, onStoreyHeight, scene, sceneError = '', calibration = null, previewPose = NO_PREVIEW_POSES, measure: measureProp, height = 540 }: FloorPlanPreviewProps) {
  const { t } = useI18n()
  // Reference sizes: the toolbar's own fields drive them; a parent may push
  // one in for a field it hosts (the model tab does that).
  const { measure: ownMeasure, bind: bindMeasure } = useActiveMeasure()
  const measure = measureProp ?? ownMeasure
  const mountRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [showModels, setShowModels] = useState(false)
  const [showBuilding, setShowBuilding] = useState(false)
  // "Walls & floor" overlay — the client's render recipe (docs/
  // schnittstellen-3d.md, "walls & floor"): outline floor plates + outer walls
  // with door gaps at the ground-floor doors.
  // Plates and walls ARE the scene — having them off by default meant the
  // preview opened without the room floors, which is the reference you dial
  // heights against (user finding 2026-07-28).
  const [showWalls, setShowWalls] = useState(true)
  // Exclusive level view: null = all levels, a number renders ONLY that
  // storey (rooms, plates, walls, figures) — the ruler and the building
  // overlay stay, the elevator shaft only shows with all levels visible.
  const [soloLevel, setSoloLevel] = useState<number | null>(null)
  // Verify mode (contract § B5a): arithmetic instead of screenshots — after
  // every rebuild the placed objects are re-measured and diffed against the
  // spec they were built from.
  const [verify, setVerify] = useState(false)
  const verifyRef = useRef(verify)
  verifyRef.current = verify
  const [verifyReport, setVerifyReport] = useState<{
    checked: number; rows: VerifyRow[]; notes: string[] } | null>(null)
  // Triangle budget of the last rebuild — what the location costs to draw.
  const [budget, setBudget] = useState<{ tris: number; meshes: number
    models: number } | null>(null)
  // How often the content was rebuilt and how long the last one took — the
  // preview's own cost, visible as numbers next to the triangle budget.
  const [rebuildStats, setRebuildStats] = useState<{ ms: number; count: number } | null>(null)
  const rebuildCountRef = useRef(0)
  // REBUILD SCHEDULING. Every trigger — a new recipe, a toggle, a model /
  // clip / texture load finishing — only marks the content dirty; ONE rebuild
  // runs per animation frame at most. Opening a location with N props used to
  // run N full rebuilds, each re-cloning everything loaded so far.
  const rebuildRafRef = useRef(0)
  const rebuildDirtyRef = useRef(false)
  // Visible = the canvas intersects the viewport AND the tab is shown. While
  // not visible nothing is rebuilt or drawn; the dirty flag waits.
  const visibleRef = useRef(typeof document === 'undefined'
    || document.visibilityState === 'visible')
  // The on-demand frame request of the live renderer (null before init and
  // after teardown) — loads and rebuilds ask it for ONE frame.
  const renderReqRef = useRef<(() => void) | null>(null)
  // Label sprite materials by "<kind>|<text>" and slot pictures by URL, kept
  // across rebuilds. Entries no rebuild used are freed at the end of the
  // next one; everything is freed on unmount. The scene marks the sprites
  // `__sharedMaterial`, so the per-rebuild disposal leaves them alone.
  const labelCacheRef = useRef<Map<string, SpriteMaterial>>(new Map())
  const slotTexRef = useRef<Map<string, SlotTexEntry>>(new Map())
  // Scene handle for the incremental rebuild (recreating the whole renderer
  // per recipe would thrash).
  const handleRef = useRef<{
    THREE: typeof import('three')
    boxes: Group
    skclone: (obj: Object3D) => Object3D
    /** The filled reference square at height 0. It is NOT level-bound, so the
     *  solo view of a BASEMENT has to see through it. */
    ground: Mesh
  } | null>(null)
  // The rebuild closure of the latest render (assigned below its definition).
  const rebuildRef = useRef<((h: NonNullable<typeof handleRef.current>,
                              current: Room[]) => void) | null>(null)
  // Cutout handle of the last rebuild (area locations): its material clones
  // must be released before the next one patches fresh clones.
  const cutoutRef = useRef<CutoutHandle | null>(null)
  // TEXTURE-SLOT material clones of the last rebuild (§ B2 v5): one per filled
  // slot per placement, each owning the picture loaded into it. They hang on
  // __noDispose subtrees (the model cache's), so the subtree walk deliberately
  // leaves them alone — this list is what frees them.
  const slotMatsRef = useRef<Material[]>([])
  // Plate + edge loop of the reference square — both are unit-sized and get
  // scaled to the payload's extent_m on every rebuild.
  const squareRef = useRef<Object3D[] | null>(null)
  // Reference-size overlay of the last rebuild (its own sprites/materials).
  const aidsRef = useRef<Group | null>(null)
  const measureRef = useRef<MeasureKey>(null)
  measureRef.current = measure
  const roomsRef = useRef(rooms)
  roomsRef.current = rooms
  const showModelsRef = useRef(showModels)
  showModelsRef.current = showModels
  const showBuildingRef = useRef(showBuilding)
  showBuildingRef.current = showBuilding
  const showWallsRef = useRef(showWalls)
  showWallsRef.current = showWalls
  const soloLevelRef = useRef(soloLevel)
  soloLevelRef.current = soloLevel
  // Wall pieces for the per-frame camera culling (a wall whose OUTSIDE
  // faces the camera hides, so the interior stays visible — recipe rule).
  const wallCullRef = useRef<Array<{
    mesh: Object3D; mx: number; mz: number; nx: number; nz: number }>>([])
  // Loaded models by key ("room:<id>" / "building") — originals live here,
  // the scene gets clones (shared geometry, nothing to dispose per rebuild).
  const cacheRef = useRef<Map<string, CacheEntry>>(new Map())
  const map3dRef = useRef(map3d)
  map3dRef.current = map3d
  // Mixamo TEST FIGURE (any humanoid character model the server offers) +
  // animation clips per kind — markers show a real animated figure; without
  // figure/clip the mannequin stays the fallback.
  const figRef = useRef<{ status: 'idle' | 'loading' | 'ready' | 'missing'; obj?: Object3D }>({ status: 'idle' })
  // The pose catalog's PLACE TYPES (plan-posen-plaetze.md § 4): a marker
  // names a group, not a clip, so the preview figure plays a pose OF that
  // group — the cycled one (`previewPose[id]`) or the group's default — and
  // that entry's `animation` is the clip kind. Until the catalog is in, the
  // figure stands idle.
  const poseCatalog = usePoseCatalog()
  const poseCatalogRef = useRef(poseCatalog)
  poseCatalogRef.current = poseCatalog
  const previewPoseRef = useRef(previewPose)
  previewPoseRef.current = previewPose
  // Surface textures per kind: the /assets listing (url + real tiling size +
  // optional PBR map URLs) plus lazily loaded THREE textures — walls/floors
  // sample them real-scale. Per-rebuild clones live in their own ownership
  // ledger so teardown frees only what this mount created (never shared
  // singletons such as `surfaceWaveNormal`).
  const surfaceListRef = useRef<{ status: 'idle' | 'loading' | 'ready'
    map: Map<string, { url: string; sizeM: number
                       material?: SurfaceMaterialSpec | null
                       maps?: SurfacePbrMaps | null
                       pbr?: SurfacePbrMode | null }> }>(
    { status: 'idle', map: new Map() })
  const surfaceTexRef = useRef<Map<string, CachedSurfaceTex | 'loading'>>(new Map())
  const ownedSurfaceClonesRef = useRef<Set<Texture>>(new Set())
  const unmountedRef = useRef(false)
  // Clip listing: per clip its kind, the half of a pair it is (`role` a/b,
  // '' = solo) and the set; `pairs[kind].geometry.roles.<role>.anchor_xz_m`
  // is where each half stands in the pair's own frame (clip +X = A → B).
  const clipListRef = useRef<{ status: 'idle' | 'loading' | 'ready' | 'missing'
    clips: Array<{ kind: string; role?: string; set: string; url: string
      height_offsets_cm?: ClipHeightOffsetsCm }>
    pairs: Record<string, { geometry?: { roles?: Record<string, { anchor_xz_m?: [number, number] }> } }> }>(
      { status: 'idle', clips: [], pairs: {} })
  // `hipsMedian` is the clip's own hips height in CLIP units, measured before
  // the position track is dropped — the figure is lowered by it again in
  // `placeFigure` (`clipHipsDrop`).
  const clipCacheRef = useRef<Map<string, { clip: AnimationClip; restObj: Object3D
    hipsMedian: number | null; heightOffsets?: ClipHeightOffsetsCm } | 'loading' | 'missing'>>(new Map())
  // The clip library's STANDING hips height (clip units) — `standHipsRef` of
  // the model viewer, the one cached reference-rig loader of every admin
  // preview. `resolved` once it answered; `value` null = neither rig nor idle
  // clip, and then nothing is put back.
  const standRefRef = useRef<{ status: 'idle' | 'loading' | 'resolved'
    value: number | null }>({ status: 'idle', value: null })

  // Run the pending rebuild NOW (if there is one and the canvas is seen).
  // Reads everything through refs — `rebuildRef` is the rebuild closure of
  // the latest render, so a load finishing long after it started still
  // builds against the current props.
  // Both are stable (refs + a state setter only), so effects and loaders of
  // any render may hold them.
  const flushRebuild = useCallback(() => {
    const h = handleRef.current
    if (!h || !rebuildDirtyRef.current || !visibleRef.current) return
    rebuildDirtyRef.current = false
    const t0 = performance.now()
    rebuildRef.current?.(h, roomsRef.current)
    const ms = performance.now() - t0
    rebuildCountRef.current += 1
    setRebuildStats({ ms, count: rebuildCountRef.current })
    renderReqRef.current?.()
  }, [])
  // Mark dirty and coalesce into the next animation frame.
  const requestRebuild = useCallback(() => {
    rebuildDirtyRef.current = true
    if (rebuildRafRef.current || !visibleRef.current) return
    rebuildRafRef.current = requestAnimationFrame(() => {
      rebuildRafRef.current = 0
      flushRebuild()
    })
  }, [flushRebuild])

  // Visibility: an IntersectionObserver on the mount plus the tab's own
  // visibility. Coming back into view catches up on a pending rebuild and
  // draws one frame (the canvas may have been resized or rebuilt meanwhile).
  useEffect(() => {
    const mount = mountRef.current
    let inView = true
    const update = () => {
      const was = visibleRef.current
      visibleRef.current = inView && document.visibilityState === 'visible'
      if (visibleRef.current && !was) {
        flushRebuild()
        renderReqRef.current?.()
      }
    }
    const io = typeof IntersectionObserver !== 'undefined' && mount
      ? new IntersectionObserver((entries) => {
          inView = entries.some((e) => e.isIntersecting)
          update()
        })
      : null
    if (io && mount) io.observe(mount)
    document.addEventListener('visibilitychange', update)
    return () => {
      io?.disconnect()
      document.removeEventListener('visibilitychange', update)
      cancelAnimationFrame(rebuildRafRef.current)
      rebuildRafRef.current = 0
    }
  }, [flushRebuild])

  useEffect(() => {
    const refresh = () => {
      clipListRef.current = { status: 'idle', clips: [], pairs: {} }
      clipCacheRef.current.clear()
      standRefRef.current = { status: 'idle', value: null }
      requestRebuild()
    }
    window.addEventListener('animation-clips-changed', refresh)
    return () => window.removeEventListener('animation-clips-changed', refresh)
  }, [requestRebuild])

  // Stand-in until the first payload: the declared REAL storey height read as
  // if k were 1. From then on `scene.storey_m` decides.
  const lh = storeyHeightM && storeyHeightM > 0 ? storeyHeightM : DEFAULT_STOREY_REAL_M

  // The whole geometry arrives from the server (contract § B1/B3) — the
  // parent holds the debounced draft request, this component only renders.
  const sceneRef = useRef<ScenePayload | null>(null)
  sceneRef.current = scene
  const calibrationRef = useRef(calibration)
  calibrationRef.current = calibration

  // ANY model mutation anywhere (panel, adjust strip, preview toolbar)
  // invalidates the module caches and lands here: drop our cached entry
  // and refetch — everything derived recomputes on the next rebuild.
  useEffect(() => {
    const onChanged = (e: Event) => {
      const det = (e as CustomEvent).detail as Model3dChange
      cacheRef.current.delete(det.roomId ? `room:${det.locationId}/${det.roomId}` : `building:${det.locationId}`)
      requestRebuild()
    }
    window.addEventListener('anima-model3d-changed', onChanged)
    return () => window.removeEventListener('anima-model3d-changed', onChanged)
  }, [locationId, requestRebuild])

  // The plan width is the ONLY scale anchor since 2026-07-28 — there is no
  // second path to derive it from a model any more (that one existed to feed
  // the per-axis height scaling, which is gone). Missing = mandatory field.
  // No BOUNDARY = the location has no area (contract v6 Nr. 1). The plan
  // width is derived from that boundary now, so its absence is the symptom,
  // not the cause — and it is no longer a lock on anything.
  const anchorMissing = !(map3d?.boundary && map3d.boundary.length >= 3)

  // Fetch a model (meta + GLB) into the cache; returns it when ready. A miss
  // is cached too — no retry storm per drag frame.
  const ensureModel = (key: string, roomId?: string): CachedModel | null => {
    const cache = cacheRef.current
    const cur = cache.get(key)
    if (cur === 'loading' || cur === 'missing') return null
    if (cur) return cur
    cache.set(key, 'loading')
    ;(async () => {
      try {
        const base = roomId
          ? `/play/rooms/${encodeURIComponent(roomId)}/model`
          : `/play/locations/${encodeURIComponent(locationId)}/model`
        // A room id is unique within its place only.
        const place = roomId ? `?location_id=${encodeURIComponent(locationId)}` : ''
        const meta = await apiGet<{ format?: string; url?: string
          rotation?: { x?: number; y?: number; z?: number }
          offset_y?: number; offset_x?: number; offset_z?: number
          width_m?: number }>(`${base}/meta${place}`)
        const fmt = (meta.format || 'glb').toLowerCase()
        if (fmt !== 'glb' && fmt !== 'gltf') throw new Error(`format ${fmt}`)
        const { createGLTFLoader } = await import('../../lib/gltfLoader')
        const gltf = await createGLTFLoader().loadAsync(meta.url || `${base}${place}`)
        cache.set(key, { obj: gltf.scene, rotation: meta.rotation || {},
                         offsetY: meta.offset_y || 0,
                         offsetX: meta.offset_x || 0,
                         offsetZ: meta.offset_z || 0,
                         widthM: meta.width_m || 0 })
      } catch {
        cache.set(key, 'missing')  // 404 = no model — the box stays
      }
      requestRebuild()
    })()
    return null
  }

  // Test figure + clip loaders (async → requestRebuild; the rebuild itself
  // stays synchronous against the caches).
  const ensureTestFigure = (): Object3D | null => {
    const f = figRef.current
    if (f.status === 'ready') return f.obj || null
    if (f.status !== 'idle') return null
    figRef.current = { status: 'loading' }
    ;(async () => {
      try {
        // Preferred: the reference figure the admin dropped into
        // shared/models/figure/ (default.fbx or .glb); fallback is the first
        // humanoid character model. The meta names the format.
        const meta = await apiGet<{ format?: string }>('/play/test-figure/meta')
        let obj: Object3D
        if ((meta.format || 'glb') === 'fbx') {
          const { FBXLoader } = await import('three/examples/jsm/loaders/FBXLoader.js')
          obj = await new FBXLoader().loadAsync('/play/test-figure/model')
        } else {
          const { createGLTFLoader } = await import('../../lib/gltfLoader')
          obj = (await createGLTFLoader().loadAsync('/play/test-figure/model')).scene
        }
        // NEUTRAL example figure: strip any textures/materials to one flat
        // clay-gray material — the preview judges placement and scale, not
        // a specific look. Replaced ONCE on the cached source; the
        // skeleton clones share the material.
        const THREE = await import('three')
        const clay = new THREE.MeshStandardMaterial({
          color: 0x9aa4af, roughness: 0.85, metalness: 0,
        })
        obj.traverse((o: Object3D) => {
          const mesh = o as Mesh
          if (!mesh.isMesh) return
          const old = mesh.material
          mesh.material = clay
          if (Array.isArray(old)) old.forEach((m) => m.dispose?.())
          else old?.dispose?.()
        })
        figRef.current = { status: 'ready', obj }
      } catch {
        figRef.current = { status: 'missing' }  // no figure → mannequin
      }
      requestRebuild()
    })()
    return null
  }
  /** The clip of `kind` — for a pair kind the half `role` ('a'/'b'), else
   *  the solo clip. Loaded lazily and cached per kind+role; `null` while it
   *  loads or when there is none. */
  const ensureClip = (kind: string, role = '') => {
    const idx = clipListRef.current
    if (idx.status === 'idle') {
      clipListRef.current = { status: 'loading', clips: [], pairs: {} }
      apiGet<{ clips?: Array<{ kind: string; role?: string; set: string; url: string
                 height_offsets_cm?: ClipHeightOffsetsCm }>
               pairs?: typeof idx.pairs }>('/assets/animation-clips')
        .then((d) => {
          clipListRef.current = { status: 'ready', clips: d.clips || [], pairs: d.pairs || {} }
          requestRebuild()
        })
        .catch(() => { clipListRef.current = { status: 'missing', clips: [], pairs: {} } })
      return null
    }
    if (idx.status !== 'ready') return null
    const cacheKey = role ? `${kind}#${role}` : kind
    const cached = clipCacheRef.current.get(cacheKey)
    if (cached === 'loading' || cached === 'missing') return null
    if (cached) return cached
    // Prefer a set-less clip, then female, then anything of the kind.
    const of = idx.clips.filter((c) => c.kind === kind && (c.role || '') === role)
    const pick = of.find((c) => !c.set) || of.find((c) => c.set === 'female') || of[0]
    if (!pick) {
      clipCacheRef.current.set(cacheKey, 'missing')
      return null
    }
    clipCacheRef.current.set(cacheKey, 'loading')
    ;(async () => {
      try {
        const { FBXLoader } = await import('three/examples/jsm/loaders/FBXLoader.js')
        const clipObj = await new FBXLoader().loadAsync(pick.url)
        const clip = clipObj.animations?.[0]
        if (!clip) throw new Error('no track')
        // The hips height the clip is played AT — measured BEFORE the track
        // goes, because dropping the track drops that information with it
        // (see `placeFigure`).
        const hipsMedian = hipsTrackMedian(clip)
        // Play IN PLACE — drop the root/hips position track (clip units are
        // Mixamo centimetres; it would fling the scaled figure around).
        clip.tracks = clip.tracks.filter(
          (tr) => !(/hips/i.test(tr.name) && tr.name.endsWith('.position')))
        clipCacheRef.current.set(cacheKey, { clip, restObj: clipObj, hipsMedian,
          heightOffsets: pick.height_offsets_cm })
      } catch {
        clipCacheRef.current.set(cacheKey, 'missing')
      }
      requestRebuild()
    })()
    return null
  }

  /** The standing reference, once `standHipsRef` has answered; `undefined`
   *  while it resolves (a rebuild is requested when it is in). */
  const ensureStandRef = (): number | null | undefined => {
    const st = standRefRef.current
    if (st.status === 'resolved') return st.value
    if (st.status === 'idle') {
      standRefRef.current = { status: 'loading', value: null }
      standHipsRef()
        .catch(() => null)
        .then((value) => {
          standRefRef.current = { status: 'resolved', value }
          requestRebuild()
        })
    }
    return undefined
  }

  // Rebuild the plan content from the current recipe + layout. Never called
  // directly — `requestRebuild` marks it dirty, `flushRebuild` runs it at most
  // once per frame (and once after scene init).
  const rebuild = (h: NonNullable<typeof handleRef.current>, current: Room[]) => {
    const { THREE, boxes } = h
    // Exclusive level view: everything level-bound derives from the
    // filtered list (plates and walls follow via usedLevels).
    const solo = soloLevelRef.current
    // The UNFILTERED list survives for lookups that must still answer for a
    // room on another storey — a marker's room is the only thing that says
    // which level the marker is on.
    const allRooms = current
    if (solo !== null) {
      current = current.filter((r) => (r.layout?.level || 0) === solo)
    }
    // A basement lies BELOW the reference square, and that square is not
    // level-bound — it stayed in the picture and covered the very storey the
    // solo view was opened for. While a level < 0 is soloed it goes ghost. The
    // edge loop stays as it is: a line hides nothing and it keeps the plan's
    // extent readable. (`depthWrite` is off for the stage in ANY case now —
    // see where the mesh is built.)
    {
      const under = solo !== null && solo < 0
      const gm = h.ground.material as Material & { opacity: number }
      gm.transparent = under
      gm.opacity = under ? 0.15 : 1
      gm.needsUpdate = true
    }
    // Scalars come FROM THE PAYLOAD (contract § A1): k = world metres per
    // real metre, storey_m = the derived storey height. Until the first
    // response arrives the preview stands on the unscaled defaults.
    const sc = sceneRef.current
    const kFac = sc ? sc.k : 1
    const lhEff = sc ? sc.storey_m : lh
    // Edge of the location's reference square in world metres. SINCE THE
    // METRIC WAVE (v6 Nr. 2) it converts NOTHING any more — every layout
    // number the preview reads is already metres. It survives as the size of
    // the stage: ground plate, storey frame, ruler offset, camera framing.
    const PLATE_M = sc?.extent_m || DEFAULT_EXTENT_M
    // ...and the stage sits over the BOUNDARY's bounding box, not around the
    // pin: a v6 plot may be drawn anywhere around its anchor, and a stage
    // centred on the pin would leave half the rooms off the plate.
    const bnd = sc?.boundary || []
    const stage = bnd.length >= 3
      ? [(Math.min(...bnd.map((p) => p[0])) + Math.max(...bnd.map((p) => p[0]))) / 2,
         (Math.min(...bnd.map((p) => p[1])) + Math.max(...bnd.map((p) => p[1]))) / 2]
      : [0, 0]
    for (const o of squareRef.current || []) {
      o.scale.set(PLATE_M, PLATE_M, 1)
      o.position.x = stage[0]
      o.position.z = stage[1]
      // THE STAGE SITS AT y = 0, full stop ("Ein Boden" E5a). It used to drop
      // 0.13 m under a natural location because that location's surfaces came
      // at 0.01 while a built one's came at 0.08/0.10 — two grounds, and the
      // stage had to duck under whichever was lower. There is one ground now:
      // storey 0 IS the datum, and the aid lies in it.
      o.position.y = 0
    }
    // A ground location brings its own floor: the stage plate would cut the
    // model at y = 0 exactly like the 3D client's tile plate did (Mondscheinsee
    // spans −0.80 … +2.69). The edge loop stays — it is the frame, not a floor.
    // `shell_area` (v5.2) deliberately does NOT match: in the interior view —
    // which this preview IS — that model is faded out, and the plate is the
    // backstop under the detail scene, exactly what the client shows close up.
    const groundLoc = (sc?.models || []).some(
      (m) => m.role === 'building' && m.display === 'ground')
    if (h.ground) h.ground.visible = !groundLoc
    const style = sc?.style
    const figBase = sc ? sc.figures.base_height_m_world : 1.7
    // Hex colour of the payload style ('#rrggbb' → three.js number).
    const hex = (c: string | undefined, fallback: number): number => {
      const v = parseInt((c || '').replace('#', ''), 16)
      return Number.isFinite(v) ? v : fallback
    }
    const visibleLevel = (lv: number) => solo === null || lv === solo

    // ── Verify (contract § B5a): arithmetic instead of screenshots ──────
    // The scene recipe is the TARGET. After building, every object is
    // re-measured in world space and diffed against the spec it came from;
    // findings travel between sessions as numbers, never as pictures.
    // The diff itself lives in @anima/scene-render — the SAME arithmetic the
    // 3D client runs, so a number measured here means the same thing there.
    // The admin preview is built around the origin, hence the zero reference.
    const verifier = new SpecVerifier(THREE)
    const VERIFY_ORIGIN = new THREE.Vector3()
    // Facts the arithmetic CANNOT check: a shell clip discards fragments, not
    // geometry, so the rendered BBox stays the unclipped one (§ B1). The
    // report names where clipping is active instead of pretending to measure it.
    const verifyNotes: string[] = []
    // THE STOREY-0 GROUND of this preview (§ A16.9). The stage is a flat plane
    // on y = 0, so the shared rule is fed a flat sampler and answers 0 for
    // every placement — the preview follows the same law as the 3D client
    // rather than being exempt from it, which is exactly what stops the two
    // renderers from drifting apart again. Give this stage relief one day and
    // the placements follow without a second rule being written.
    const STAGE_DATUM_Y = 0
    const stageGround = flatGround(STAGE_DATUM_Y)
    const groundLiftOf = (spec: SceneModelSpec): number =>
      (spec.role === 'building' ? 0
        : storeyGroundLift(spec.level, spec.anchor[0], spec.anchor[1],
                           STAGE_DATUM_Y, stageGround))
    const verifyPlacement = (obj: Object3D, spec: SceneModelSpec) => {
      if (spec.clip_outline?.length) {
        verifyNotes.push(`${spec.role}:${spec.id} clip: ${spec.clip_outline.length} points`)
      }
      verifier.placement(obj, spec, VERIFY_ORIGIN, 0, groundLiftOf(spec))
    }
    // The building entry is fetched regardless of the overlay toggle — the
    // model panel's fields read it.
    // Keyed by LOCATION: a plain 'building' key survived a location switch,
    // so the preview kept showing the previous location's model until the
    // whole editor unmounted (user finding 2026-07-28). Room ids are unique
    // on their own.
    const bAnchor = ensureModel(`building:${locationId}`)
    // Recursive disposal that BAILS on __noDispose subtrees — cached-model
    // and test-figure clones share geometry/materials with their caches
    // (a plain traverse would visit and kill the shared resources).
    const disposeSafe = (o: Object3D) => {
      if (o.userData.__noDispose) {
        // The subtree's geometry/textures belong to the cache — but a shell
        // clip put PRIVATE material clones on it (§ B1), and those are ours.
        disposeClipMaterials(o)
        disposeCutMaterials(o)
        return
      }
      const mesh = o as Mesh
      // A sprite's geometry is three's ONE module-level quad shared by every
      // sprite — disposing it per rebuild only forced a re-upload.
      if (!(o as Sprite).isSprite) mesh.geometry?.dispose?.()
      const m = mesh.material as Material | Material[] | undefined
      // Per-mesh surface texture clones are freed via `ownedSurfaceClonesRef`
      // so shared singletons (e.g. water's procedural wave normal) stay untouched.
      const disposeMat = (x: Material) => {
        x.dispose?.()
      }
      if (!o.userData.__sharedMaterial) {
        if (Array.isArray(m)) m.forEach(disposeMat)
        else if (m) disposeMat(m)
      }
      for (const c of o.children) disposeSafe(c)
    }
    // The previous rebuild's cutout clones go before the subtree does — they
    // sit on __noDispose clones that disposeSafe deliberately leaves alone.
    cutoutRef.current?.dispose()
    cutoutRef.current = null
    // Slot clones: the MATERIAL only. Their maps are not theirs — a picture
    // belongs to the slot cache below, a `glass` clone keeps the modelled
    // map of the model cache — and there is no mirror render target to free,
    // because `withoutMirrors` never lets a mirror preset through. (Which is
    // why this is not `disposeSlotMaterials`: that one frees the maps too.)
    // Emptied IN PLACE: the unmount cleanup holds this very array.
    for (const m of slotMatsRef.current.splice(0)) m.dispose()
    for (const tx of ownedSurfaceClonesRef.current) tx.dispose()
    ownedSurfaceClonesRef.current.clear()
    for (const child of [...boxes.children]) {
      boxes.remove(child)
      disposeSafe(child)
    }

    // ── Cached labels + slot pictures ──────────────────────────────────
    // Every key this rebuild asks for is recorded; whatever the previous
    // rebuild had and this one did not use is freed at the end.
    const labelUsed = new Set<string>()
    const slotTexUsed = new Set<string>()
    /** A canvas label sprite, its material shared across rebuilds by `key`
     *  (which must name everything `paint` draws). */
    const labelSprite = (key: string, w: number, hgt: number,
                         paint: (ctx: CanvasRenderingContext2D) => void): Sprite => {
      labelUsed.add(key)
      let mat = labelCacheRef.current.get(key)
      if (!mat) {
        const c = document.createElement('canvas')
        c.width = w
        c.height = hgt
        const ctx = c.getContext('2d')
        if (ctx) paint(ctx)
        mat = new THREE.SpriteMaterial({
          map: new THREE.CanvasTexture(c), transparent: true, depthTest: false,
        })
        labelCacheRef.current.set(key, mat)
      }
      const spr = new THREE.Sprite(mat)
      spr.userData.__sharedMaterial = true
      return spr
    }
    /** The slot loader handed to `applySlotMaterials`: one texture per URL
     *  for the life of the preview. `onError` still reaches every material
     *  that hung the picture — queued while it loads, and for an already
     *  failed URL as a microtask, i.e. AFTER `applySlotMaterials` has set the
     *  map it is meant to take back off. */
    const loadSlotTexture = (url: string, onError?: () => void): Texture => {
      slotTexUsed.add(url)
      const cache = slotTexRef.current
      let entry = cache.get(url)
      if (!entry) {
        const e: SlotTexEntry = { tex: null as unknown as Texture, failed: false, waiters: [] }
        e.tex = new THREE.TextureLoader().load(url,
          () => { e.waiters = null; renderReqRef.current?.() },
          undefined,
          () => {
            const waiting = e.waiters || []
            e.failed = true
            e.waiters = null
            for (const f of waiting) f()
            renderReqRef.current?.()
          })
        cache.set(url, e)
        entry = e
      }
      if (onError) {
        if (entry.failed) queueMicrotask(onError)
        else entry.waiters?.push(onError)
      }
      return entry.tex
    }

    const deg = (v?: number) => ((v || 0) * Math.PI) / 180

    // ── THE placement routine (contract § B2) ──────────────────────────
    // Building, room diorama and prop differ only in the SPEC the server
    // sends — never in code. Chain: fix_euler ('XYZ') on the inner group →
    // measure → ONE uniform scale (max_m / measured extent) → yaw as the
    // PARENT rotation (never
    // combined into one Euler, an x/z fix would tilt with it) → measure the
    // result and seat its BBox on bottom_y / anchor.
    const placeSpec = (source: Object3D, spec: SceneModelSpec): Object3D => {
      const outer = placeModelSpec(THREE, source, spec)
      // The same lift the 3D client applies (§ A16.9); on this flat stage it
      // is 0 — the call is what matters, not the number it returns today.
      const lift = groundLiftOf(spec)
      outer.position.y += lift
      outer.userData.__noDispose = true
      boxes.add(outer)
      if (spec.water) {
        for (const water of buildPropWater(THREE, spec.water, lift)) {
          // Water is already in placement world coordinates. Only its
          // geometry belongs to us; scene-render owns the shared material.
          water.userData.__sharedMaterial = true
          boxes.add(water)
        }
      }
      // THE TEXTURE SLOTS of this placement (§ B2 v5) — the SAME routine the
      // 3D client calls, so a poster hangs at the same brightness in both. It
      // runs FIRST of the material passes: the clip and the cut below clone
      // what they traverse, and a picture written here rides into their clones.
      // No mirror options: mirror presets are filtered out (`withoutMirrors`).
      slotMatsRef.current.push(
        ...applySlotMaterials(THREE, outer, withoutMirrors(spec.slots),
                              loadSlotTexture))
      // Room clip (§ B1): the client discards diorama fragments outside the
      // room hull — without the same call here the preview showed the FULL
      // diorama including its baked surroundings and diverged massively from
      // the client. Preview coordinates ARE payload world coordinates, so
      // the polygon applies as-is; disposeSafe already frees the clones.
      if (spec.clip_outline?.length) {
        applyClipOutline(THREE, outer, spec.clip_outline)
      }
      // The prop DEPTH CUT (§ B2 addendum 2026-08-23) — after `boxes.add`,
      // because the plane is world space and only a mounted object knows its
      // parent chain. On this stage that chain is the identity, so the
      // preview's plane is the payload's plane unchanged; in the 3D client
      // the tile group turns it. Same call, same picture.
      applyDepthCut(THREE, outer, spec.cut_plane)
      if (verifyRef.current) verifyPlacement(outer, spec)
      return outer
    }

    // Prop meshes by URL — the URL comes from the spec, everything else about
    // the prop (fix, size, placeholder) is already in it. Keyed by URL and not
    // by prop id since the model variants (E2.3): two placements of the SAME
    // prop may legitimately show two different meshes, and an id key would
    // hand the first one's mesh to all of them.
    const ensurePropModel = (url: string): CachedModel | null => {
      const key = `prop:${url}`
      const cur = cacheRef.current.get(key)
      if (cur === 'loading' || cur === 'missing') return null
      if (cur) return cur
      cacheRef.current.set(key, 'loading')
      ;(async () => {
        try {
          const { createGLTFLoader } = await import('../../lib/gltfLoader')
          const gltf = await createGLTFLoader().loadAsync(url)
          cacheRef.current.set(key, { obj: gltf.scene, rotation: {},
            offsetY: 0, widthM: 0 })
        } catch {
          cacheRef.current.set(key, 'missing')
        }
        requestRebuild()
      })()
      return null
    }
    // ── Surface textures: real-scale sampling for walls + room floors ──
    const ensureSurfaceList = (): boolean => {
      const s = surfaceListRef.current
      if (s.status !== 'idle') return s.status === 'ready'
      s.status = 'loading'
      apiGet<Array<{ kind?: string; url?: string; size_m?: number
                     material?: SurfaceMaterialSpec | null
                     maps?: SurfacePbrMaps | null
                     pbr?: SurfacePbrMode | null }>>(
        '/assets/surface-textures')
        .then((list) => {
          for (const entry of Array.isArray(list) ? list : []) {
            if (entry?.kind && entry.url)
              s.map.set(entry.kind, { url: entry.url, sizeM: entry.size_m || 1,
                                material: entry.material ?? null,
                                maps: entry.maps ?? null,
                                pbr: entry.pbr ?? null })
          }
        })
        .catch(() => {})
        .finally(() => { s.status = 'ready'; requestRebuild() })
      return false
    }
    // Loaded albedo (RepeatWrapping, sRGB) + optional linear normal/ORM maps
    // (§ A9 R1/R2) + real-world tile size, or null while loading / when the
    // kind has no texture (color hint stays).
    const ensureSurfaceTex = (kind: string): CachedSurfaceTex | null => {
      if (!ensureSurfaceList()) return null
      const info = surfaceListRef.current.map.get(kind)
      if (!info) return null
      const cache = surfaceTexRef.current
      const cur = cache.get(kind)
      if (cur === 'loading') return null
      if (cur) return cur
      cache.set(kind, 'loading')
      const loader = new THREE.TextureLoader()
      const loadOne = (u?: string): Promise<Texture | null> =>
        u ? loader.loadAsync(u).catch(() => null) : Promise.resolve(null)
      const wantPbr = !!(info.maps?.normal && info.maps?.orm)
      void Promise.all([
        loadOne(info.url),
        wantPbr ? loadOne(info.maps?.normal) : Promise.resolve(null),
        wantPbr ? loadOne(info.maps?.orm) : Promise.resolve(null),
      ]).then(([tex, normalRaw, ormRaw]) => {
        if (unmountedRef.current) {
          tex?.dispose()
          normalRaw?.dispose()
          ormRaw?.dispose()
          return
        }
        if (!tex) {
          normalRaw?.dispose()
          ormRaw?.dispose()
          cache.set(kind, { tex: null, normal: null, orm: null, ao: false, sizeM: info.sizeM })
          return
        }
        tex.wrapS = THREE.RepeatWrapping
        tex.wrapT = THREE.RepeatWrapping
        tex.colorSpace = THREE.SRGBColorSpace
        // R2: any missing or failed PBR map download renders albedo only.
        let normal: Texture | null = null
        let orm: Texture | null = null
        if (wantPbr && normalRaw && ormRaw) {
          normalRaw.wrapS = THREE.RepeatWrapping
          normalRaw.wrapT = THREE.RepeatWrapping
          normalRaw.colorSpace = THREE.NoColorSpace
          ormRaw.wrapS = THREE.RepeatWrapping
          ormRaw.wrapT = THREE.RepeatWrapping
          ormRaw.colorSpace = THREE.NoColorSpace
          ormRaw.channel = 0
          normal = normalRaw
          orm = ormRaw
        } else {
          normalRaw?.dispose()
          ormRaw?.dispose()
        }
        cache.set(kind, { tex, normal, orm, ao: info.pbr === 'full', sizeM: info.sizeM })
        requestRebuild()
      })
      return null
    }

    // ── Figures ────────────────────────────────────────────────────────
    // ONE figure routine for markers and the comparison figure: the real
    // Mixamo test figure with the requested clip, else the mannequin. Height
    // is ALWAYS figures.base_height_m_world from the payload — the figure is
    // the fixed reference, it never scales with a slider. World coordinates,
    // bottom seated on `y`; `facing` is the world compass (0 = south).
    const placeFigure = (opts: { x: number; y: number; z: number
                                 animation?: string
                                 /** half of a pair clip ('a'/'b'), '' = solo */
                                 role?: string
                                 surfaceGroup?: string
                                 facing?: number
                                 tilt?: number; roll?: number
                                 /** a place's figure (marker colour), not the
                                  *  comparison figure */
                                 marker?: boolean
                                 label?: string }) => {
      const fig = new THREE.Group()
      const figSrc = ensureTestFigure()
      const kinds = clipListRef.current.clips.map((c) => c.kind)
      const kind = opts.animation
        || (kinds.includes('idle') ? 'idle' : kinds.includes('stand') ? 'stand' : kinds[0])
      const anim = figSrc && kind ? ensureClip(kind, opts.role || '') : null
      // A posed figure waits for the standing reference like it waits for its
      // clip: drawn before it, it would stand at its bind hips height.
      const standRef = anim ? ensureStandRef() : undefined
      if (figSrc && anim && standRef !== undefined) {
        const inst = h.skclone(figSrc)
        const pivot = new THREE.Group()
        pivot.add(inst)
        // Up-axis fix measured on the REST skeletons (never the animated
        // pose) — same logic as the model viewer.
        const hipsOf = (root: Object3D): Object3D | null => {
          let found: Object3D | null = null
          root.traverse((o) => { if (!found && /hips/i.test(o.name)) found = o })
          return found
        }
        const modelHips = hipsOf(inst)
        const clipHips = hipsOf(anim.restObj)
        if (modelHips?.parent && clipHips?.parent) {
          inst.updateMatrixWorld(true)
          anim.restObj.updateMatrixWorld(true)
          const restModel = modelHips.parent.getWorldQuaternion(new THREE.Quaternion())
          const restClip = clipHips.parent.getWorldQuaternion(new THREE.Quaternion())
          let bestRx = 0
          let bestAngle = Infinity
          for (const rx of [0, Math.PI / 2, -Math.PI / 2, Math.PI]) {
            const cand = new THREE.Quaternion()
              .setFromEuler(new THREE.Euler(rx, 0, 0)).multiply(restModel)
            const angle = cand.angleTo(restClip)
            if (angle < bestAngle) { bestAngle = angle; bestRx = rx }
          }
          pivot.rotation.x = bestRx
        }
        // SIZE AND ANCHOR COME FROM THE BIND POSE, through the shared routine
        // (@anima/scene-render `figure.ts`) — soles on 0, XZ centred, scaled
        // to the payload's figure height. The clip is played AFTERWARDS and
        // never re-grounds the body: how far the root sits below the marked
        // surface is what `root_offset` says (see the marker loop below), and
        // measuring the pose here would count that drop a second time.
        anchorFigureBind(THREE, pivot, figBase)
        // …but the clip's OWN hips height is the second, independent term,
        // and it went out with the position track above. Put it back: without
        // it sit, sleep and idle are all drawn at the same bind height and a
        // seated figure floats 0.43 m over its marker. `standRef` is the
        // library's standing reference (the reference rig's rest hips height,
        // the idle clip's hips median only when no rig is served), resolved
        // above through the model viewer's `standHipsRef` — the same rule and
        // the same cached rig load as the other admin previews and the 3D
        // client. Applied to the PIVOT, inside `fig`: the label stays on the
        // marker, and a tilt/roll turns the drop with the body, the way the
        // 3D client's retargeted hips track does.
        const hipsBindY = modelHips
          ? modelHips.getWorldPosition(new THREE.Vector3()).y
          : null
        pivot.position.y -= clipHipsDrop(hipsBindY, anim.hipsMedian, standRef)
        // STATIC POSE: one evaluation at t = 0 writes the clip's first frame
        // into the bones, and they keep it — nothing animates in this preview
        // (it judges where a body sits, not how it moves). The mixer is
        // deliberately NOT kept or stopped: stopping an action restores the
        // bind pose, and an unreferenced mixer goes with the clone.
        const mixer = new THREE.AnimationMixer(inst)
        mixer.clipAction(anim.clip).play()
        mixer.update(0)
        pivot.userData.__noDispose = true
        fig.add(pivot)
      } else {
        // Mannequin fallback while figure/clip/standing reference load (or
        // figure/clip are missing) — same
        // height as the real figure would be.
        const tgt = figBase
        const figMat = new THREE.MeshStandardMaterial({
          color: opts.marker ? AID.marker : AID.figure,
          transparent: true, opacity: 0.85,
        })
        const body = new THREE.Mesh(
          new THREE.CapsuleGeometry(0.055 * tgt, 0.62 * tgt, 4, 10), figMat)
        body.position.y = 0.42 * tgt
        fig.add(body)
        const head = new THREE.Mesh(
          new THREE.SphereGeometry(0.09 * tgt, 12, 12), figMat)
        head.position.y = 0.88 * tgt
        fig.add(head)
        // Facing nose — only when a facing is set (0 = south/+Z, 90 = east/+X;
        // unset = the client decides, so the preview stays direction-less).
        if (opts.facing !== undefined) {
          const nose = new THREE.Mesh(
            new THREE.ConeGeometry(0.05 * tgt, 0.16 * tgt, 10), figMat)
          nose.rotation.x = Math.PI / 2
          nose.position.set(0, 0.74 * tgt, 0.14 * tgt)
          fig.add(nose)
        }
      }
      // Facing is the compass, tilt/roll lean the figure out of the upright —
      // applied in the figure's own frame, i.e. AFTER the yaw ('YXZ' puts the
      // yaw first, so tilt stays "head up/down" and roll "sideways").
      fig.rotation.order = 'YXZ'
      fig.rotation.set(deg(opts.tilt), deg(opts.facing ?? 0), deg(opts.roll))
      if (opts.label) {
        const text = opts.label.slice(0, 14)
        const msprite = labelSprite(`marker|${text}`, 128, 40, (mctx) => {
          mctx.font = '600 22px sans-serif'
          mctx.textAlign = 'center'
          mctx.textBaseline = 'middle'
          mctx.shadowColor = 'rgba(0,0,0,0.9)'
          mctx.shadowBlur = 5
          mctx.fillStyle = AID.markerLabel
          mctx.fillText(text, 64, 20)
        })
        msprite.scale.set(1.3, 0.4, 1)
        msprite.position.y = figBase * 1.15
        fig.add(msprite)
      }
      fig.position.set(opts.x,
        opts.y + clipHeightOffsetM(anim?.heightOffsets, opts.surfaceGroup, figBase), opts.z)
      boxes.add(fig)
      return fig
    }

    // ── Models (contract § B2): every mesh through the ONE routine ──────
    // Which meshes exist and where they go is the payload's business; the
    // toggles only decide what is SHOWN.
    // Top of the placed building shell — the metre ruler reaches up to it.
    let buildingTopY = 0
    const roomsWithModel = new Set(
      (sc?.models || []).filter((m) => m.role === 'room').map((m) => m.room_id))
    for (const spec of sc?.models || []) {
      if (!visibleLevel(spec.level)) continue
      if (spec.role === 'building') {
        if (!showBuildingRef.current || !bAnchor) continue
        if (!bAnchor.ghost) {
          // Keep the model's own textures — a flat gray ghost was near
          // invisible on the dark canvas. Unlit (basic) + semi-transparent +
          // no depth write: clearly the building, rooms shine through.
          const g = bAnchor.obj.clone(true)
          g.traverse((o: Object3D) => {
            const mesh = o as Mesh
            if (!mesh.isMesh) return
            const src = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material
            const map = (src as { map?: unknown })?.map || null
            mesh.material = new THREE.MeshBasicMaterial({
              map: map as never, color: 0xffffff,
              transparent: true, opacity: 0.55, depthWrite: false,
            })
          })
          bAnchor.ghost = g
        }
        const placed = placeSpec(bAnchor.ghost, spec)
        placed.updateMatrixWorld(true)
        const bb = new THREE.Box3().setFromObject(placed)
        buildingTopY = bb.max.y
        // Area location: the model keeps standing and gets its holes. The
        // preview IS the interior view, so they are always on — no fade state
        // to follow here. Polygons are world metres around the origin, which
        // is exactly where this preview builds.
        if (spec.cutouts?.length) {
          cutoutRef.current = applyCutouts(THREE, placed, spec.cutouts)
          cutoutRef.current.setEnabled(true)
        }
        continue
      }
      if (spec.role === 'room') {
        if (!showModelsRef.current) continue
        const entry = ensureModel(`room:${locationId}/${spec.id}`, spec.id)
        if (entry) placeSpec(entry.obj, spec)
        continue
      }
      // Props: the mesh when there is one, else the payload's placeholder
      // box (dims × k, already world metres) — a placement is never dropped.
      // Tier (§ B1 variants): stage 1 requests `full` everywhere — the
      // distance-based choice is stage 3 (plan-3d-lod-und-betreten.md).
      // …and WHICH model variant of the prop (E2.3) is the spec's business,
      // not the preview's: `pickModelVariant` reads the resolved `variant`
      // index the server put on the placement.
      const propUrl = pickModelVariant(spec, 'full')
      const entry = propUrl ? ensurePropModel(propUrl) : null
      if (entry) {
        placeSpec(entry.obj, spec)
      } else if (spec.placeholder_dims) {
        // The builder's box sits on its own bottom face, so it seats on
        // bottom_y like a placed mesh — the wireframe look stays ours.
        const standIn = buildPlaceholder(THREE, spec.placeholder_dims,
          new THREE.MeshBasicMaterial({ color: AID.placeholder, wireframe: true }))
        // `+rad` since E4 (§ A1.1) — the FOURTH renderer of `spec.yaw_deg`,
        // next to `placeModelSpec` (@anima/scene-render), the 3D client's own
        // placeholder and the model viewer. Its sibling real mesh two lines up
        // goes through `placeSpec` → `placeModelSpec`, so a minus here would
        // draw the stand-in of a prop at yaw 30 turned to −30 while the mesh
        // that replaces it stands at +30 — in the one surface whose whole job
        // is judging placement.
        standIn.rotation.y = deg(spec.yaw_deg)
        standIn.position.set(spec.anchor[0], spec.bottom_y, spec.anchor[1])
        boxes.add(standIn)
        // A stand-in for a CUT prop is cut too — same reason as in the client.
        applyDepthCut(THREE, standIn, spec.cut_plane)
      }
    }

    current.forEach((room, idx) => {
      const lay = room.layout
      // The YARD has no room shape to preview (§ A13a): its layout is
      // placements only, and those arrive as ordinary prop specs in the scene
      // payload above — drawn there like every other prop.
      if (!hasRect(lay)) return
      const palette = style?.room_palette || []
      const color = hex(palette[idx % (palette.length || 1)], 0x58a6ff)
      // Metres, verbatim (contract v6 Nr. 2): the layout rect IS the payload
      // frame — min corner in local metres around the pin, size in metres.
      const w = lay.w
      const d = lay.d
      const level = lay.level || 0
      const floorY = level * lhEff
      const cy = floorY + lhEff / 2
      // Editor overlay only: the room RECTANGLE as placed (the diorama has
      // its own anchor in the payload and is drawn above).
      const cx = lay.x + lay.w / 2
      const cz = lay.y + lay.d / 2
      const model = showModelsRef.current && room.id && roomsWithModel.has(room.id)

      // Label; the box only when no model stands in.
      // A drawn hull renders as its extruded polygon prism instead of the box.
      const roomGroup = new THREE.Group()
      if (!model) {
        // Outdoor rooms (always_visible — terraces, gardens) get NO body at
        // all: only their outline as a flat line loop on the ground — the
        // floor TEXTURE below (surfaces.floor / level plate / terrain) is
        // what one sees.
        const outdoorStandin = !!lay.always_visible
        const boxH = outdoorStandin ? 0.02 : lhEff * 0.94
        const mat = new THREE.MeshStandardMaterial({ color, transparent: true, opacity: 0.5 })
        let box: Mesh
        if (lay.outline?.length) {
          // Shape plane XY maps to world XZ after rotation.x = -π/2
          // (shape y → -z, extrusion +z → +y), so points go in as (x, -z).
          const shape = new THREE.Shape()
          lay.outline.forEach(([u, v], i) => {
            // Room-local metres, re-centred on the group (which sits at the
            // rectangle's centre).
            const px = u - w / 2
            const pz = v - d / 2
            if (i === 0) shape.moveTo(px, -pz)
            else shape.lineTo(px, -pz)
          })
          shape.closePath()
          box = new THREE.Mesh(
            new THREE.ExtrudeGeometry(shape, { depth: boxH, bevelEnabled: false }), mat)
          box.rotation.x = -Math.PI / 2
          box.position.y = -boxH / 2
        } else {
          box = new THREE.Mesh(new THREE.BoxGeometry(w, boxH, d), mat)
        }
        if (outdoorStandin) {
          // Ground the outline on the storey floor (the group sits
          // mid-storey; the prism geometry spans 0..boxH, the box is centred).
          box.position.y = lay.outline?.length
            ? -lhEff / 2
            : -lhEff / 2 + boxH / 2
        }
        const edges = new THREE.LineSegments(
          new THREE.EdgesGeometry(box.geometry),
          new THREE.LineBasicMaterial({ color }),
        )
        edges.rotation.copy(box.rotation)
        edges.position.copy(box.position)
        if (!outdoorStandin) roomGroup.add(box)  // outdoor: lines only
        roomGroup.add(edges)
      }

      // Name label as a canvas sprite floating above the box.
      const roomLabel = (room.name || room.id || '').slice(0, 18)
      const sprite = labelSprite(`room|${roomLabel}`, 256, 64, (ctx) => {
        ctx.font = '600 26px sans-serif'
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.shadowColor = 'rgba(0,0,0,0.9)'
        ctx.shadowBlur = 6
        ctx.fillStyle = '#fff'
        ctx.fillText(roomLabel, 128, 32)
      })
      sprite.scale.set(3.2, 0.8, 1)
      sprite.position.y = lhEff * 0.62
      roomGroup.add(sprite)

      // The group does NOT yaw: x/y/w/d are the rectangle AS PLACED
      // (layout.rotation only orients the room MODEL, which the payload
      // spec already carries).
      roomGroup.position.set(cx, cy, cz)
      boxes.add(roomGroup)
    })

    // ── Markers (payload, world coordinates) ──────────────────────────
    // Built from ALL rooms, not the solo-filtered list: a marker carries no
    // level of its own, only its `room_id`. Looked up in the filtered list, a
    // room on another storey was simply absent — and an absent level used to
    // pass the visibility check, so the solo view showed every storey's
    // figures anyway.
    const levelOfRoom = new Map<string, number>(
      allRooms.filter((r) => r.id && r.layout)
        .map((r) => [r.id as string, r.layout!.level || 0]))
    // A marker whose room cannot be placed on a level does not belong to the
    // soloed storey either — with a solo active it stays hidden.
    const visibleMarkerLevel = (lv: number | undefined) =>
      lv === undefined ? solo === null : visibleLevel(lv)
    // Calibration figure (§ B2a): the FIXED 1.70 m reference INSIDE the room
    // — the admin dials width_m until the furniture matches it, and walk_y
    // until it stands on the visible floor. It never scales with either.
    const calib = calibrationRef.current
    if (sc && calib?.roomId) {
      const room = current.find((r) => r.id === calib.roomId)
      const lay = room?.layout
      // The calibration figure is dialled against a ROOM's diorama; the yard
      // has neither rectangle nor model (§ A13a).
      if (hasRect(lay) && visibleLevel(lay.level || 0)) {
        const spec = sc.models.find(
          (m) => m.role === 'room' && m.room_id === calib.roomId)
        const plate = sc.plates.find((p) => p.room_id === calib.roomId)
        const at = calib.at
        placeFigure({
          // `at` is METRES from the room's min corner (v6 Nr. 2), like every
          // other room-local position the editor hands over.
          x: at ? lay.x + at[0] : spec?.anchor[0] ?? lay.x + lay.w / 2,
          // Standing height: the room's declared walkable floor, else the
          // room plate, else the storey floor — all from the payload.
          y: spec?.walk_y_world ?? plate?.top_y ?? (lay.level || 0) * lhEff,
          z: at ? lay.y + at[1] : spec?.anchor[1] ?? lay.y + lay.d / 2,
          facing: 0,
        })
      }
    }
    // PLACES (plan-posen-plaetze.md § 4): room markers AND the props' places,
    // both already composed into world coordinates by the server — the
    // anchor and ONE slot point per unit of capacity. A test figure sits on
    // every slot, playing the marker's preview pose (the cycled one, else
    // the default of its place type — `previewEntry`), numbered per room; a
    // multi-slot place counts its slots after the dot.
    //
    // A PAIR pose is one clip in two halves around ONE anchor: the server
    // seats a pair at the marker CENTRE (`places.assign_pair`) and turns the
    // clip frame by `facing − 90° + yaw_offset` (`places.pair_yaw`), each
    // half standing at its sidecar `anchor_xz_m` in that frame. The preview
    // does the same — A and B around `at_world`, not one per slot.
    const markerNo = new Map<string, number>()
    const pairs = clipListRef.current.pairs
    for (const marker of sc?.markers || []) {
      if (!visibleMarkerLevel(levelOfRoom.get(marker.room_id))) continue
      const n = (markerNo.get(marker.room_id) || 0) + 1
      markerNo.set(marker.room_id, n)
      const entry = previewEntry(poseCatalogRef.current, marker.group,
                                 previewPoseRef.current[marker.id])
      const kind = entry?.animation || undefined
      const slots = marker.slots
      const name = marker.label || marker.group
      // y_world is the SURFACE; the figure's root sits root_offset below it
      // (a seated body touches at the buttocks). ONE routine for the 3D
      // client, this preview and the prop viewer — the number comes from
      // the payload, never from a measurement taken here.
      const rootY = figureRootY(marker.y_world, marker.root_offset)
      const pair = kind ? pairs[kind] : undefined
      if (pair) {
        // The shared package's mirror of the server's seating (`pairPoints`:
        // centre, `facing − 90° + yaw_offset`, `_rotate`) — the payload
        // carries the slots but not a pair's halves.
        const yawOffset = entry?.yaw_offset || 0
        const yawDeg = (pairYaw(marker.facing, yawOffset) * 180) / Math.PI
        const role = (r: 'a' | 'b'): [number, number] =>
          pair.geometry?.roles?.[r]?.anchor_xz_m || [0, 0]
        const pts = pairPoints(marker.at_world, marker.facing, yawOffset,
                               { a: role('a'), b: role('b') })
        for (const role of ['a', 'b'] as const) {
          placeFigure({
            x: pts[role][0],
            y: rootY,
            z: pts[role][1],
            animation: kind, role, facing: yawDeg,
            surfaceGroup: marker.group,
            tilt: marker.tilt, roll: marker.roll,
            marker: true,
            label: `${n}${role.toUpperCase()} · ${name}`,
          })
        }
        continue
      }
      slots.forEach(([sx, sz], i) => {
        placeFigure({
          x: sx,
          y: rootY,
          z: sz,
          animation: kind, facing: marker.facing,
          surfaceGroup: marker.group,
          tilt: marker.tilt, roll: marker.roll,
          marker: true,
          label: slots.length > 1 ? `${n}.${i + 1} · ${name}` : `${n} · ${name}`,
        })
      })
    }

    // Building outline + elevator (AV3D-12): the drawn contour per used
    // level (walls are the client's job — the preview shows the shape) and
    // the elevator as a translucent shaft through all levels.
    const m3 = map3dRef.current
    // The levels in play come from the payload (the server decides what a
    // "used level" is); before the first response the rooms stand in.
    const usedLevels = sc
      ? sc.levels.map((l) => l.level)
      : Array.from(new Set(current.filter((r) => r.layout)
          .map((r) => r.layout!.level || 0)))
    // THE CONTOUR IS PER STOREY (plan-grundriss-werkbank.md § G): a building
    // that narrows upwards has a different polygon on the storeys above, so
    // the line is resolved for each of them through the same cascade the
    // composer uses (`levelOutline`). Drawing `map3d.outline` on every storey
    // — what this did before 2026-09-06 — put the wide ground-floor line over
    // the narrow plate and walls the payload had already sent, and the 3D
    // preview then contradicted the 2D plan next to it.
    for (const lv of (usedLevels.length ? usedLevels : [0])) {
      const pts = levelOutline(m3, lv)
      if (pts.length < 3) continue
      // LOCAL METRES since v6 Nr. 2 — the same frame as the boundary, so the
      // points go into the scene unconverted.
      const base = pts.map(([x, z]) => [x, z] as [number, number])
      base.push(base[0])
      const geo = new THREE.BufferGeometry().setFromPoints(
        base.map(([x, z]) => new THREE.Vector3(x, lv * lhEff + 0.02, z)))
      boxes.add(new THREE.Line(geo, new THREE.LineBasicMaterial({
        color: 0x58a6ff, transparent: true, opacity: lv === 0 ? 0.9 : 0.45,
      })))
    }
    // ── Server-composed primitives (contract § B1) ──────────────────────
    // plates / walls / extras arrive FINISHED: world metres around the tile
    // centre, split around every opening, coloured by `style`. Nothing here
    // decides geometry — the boxes and extrusions themselves are built by
    // @anima/scene-render, the same routines the 3D client runs. What stays
    // here is the MATERIAL (preview colours, texture tiling) and the view
    // state (level solo, toggles, the camera culling that uses the delivered
    // outward_normal).
    wallCullRef.current = []
    // Every colour/opacity below is the payload's — there is no local
    // default to fall back to, because without the payload there is nothing
    // to paint in the first place.
    const wallColor = hex(sc?.style.wall_color, 0xffffff)
    const floorColor = hex(sc?.style.floor_color, 0xffffff)
    const glassColor = hex(sc?.style.glass_color, 0xffffff)
    const glassOpacity = sc?.style.glass_opacity ?? 1
    // The DOOR LEAF (2026-08-25) — the second pane kind, opaque and dark.
    const doorColor = hex(sc?.style.door_color, 0x4a3a2e)
    const upperWall = sc?.style.upper_wall_opacity ?? 1
    const upperFloor = sc?.style.upper_floor_opacity ?? 1
    // Clone one kind's loaded textures for a single primitive, copying wrap,
    // repeat and offset from the albedo clone onto normal/ORM and recording
    // every created clone in the mount's ownership ledger.
    const cloneSurfaceTextures = (info: CachedSurfaceTex, repeatPerM?: number) => {
      const map = info.tex!.clone()
      if (repeatPerM !== undefined) map.repeat.set(repeatPerM, repeatPerM)
      map.needsUpdate = true
      ownedSurfaceClonesRef.current.add(map)
      const follow = (src: Texture | null, channel?: number): Texture | null => {
        if (!src) return null
        const c = src.clone()
        c.wrapS = map.wrapS
        c.wrapT = map.wrapT
        c.repeat.copy(map.repeat)
        c.offset.copy(map.offset)
        if (channel !== undefined) c.channel = channel
        c.needsUpdate = true
        ownedSurfaceClonesRef.current.add(c)
        return c
      }
      return {
        map,
        normalMap: follow(info.normal),
        ormMap: follow(info.orm, 0),
        ao: info.ao,
      }
    }

    if (sc && showWallsRef.current) {
      // Floor slabs of the DECLARED storeys — upper floors and basements.
      // Storey 0 has none since E5a; its floors come from `floor_plan` below.
      // A textured kind tiles at its REAL size (size_m × k).
      for (const plate of sc.plates) {
        if (!visibleLevel(plate.level) || plate.outline.length < 3) continue
        const upper = plate.opacity_role === 'upper'
        const info = plate.texture_kind ? ensureSurfaceTex(plate.texture_kind) : null
        let mat: Material
        // Look of the KIND from the shared package — the same lake as in the
        // 3D client; matte stays the default.
        const kindMat = plate.texture_kind
          ? surfaceListRef.current.map.get(plate.texture_kind)?.material ?? null : null
        if (info?.tex) {
          const tile = info.sizeM * kFac
          const maps = cloneSurfaceTextures(info, 1 / tile)
          mat = surfaceMaterial(THREE, { material: kindMat, ...maps,
            transparent: upper, opacity: upper ? upperFloor : 1 })
        } else {
          mat = surfaceMaterial(THREE, { material: kindMat, color: floorColor,
            transparent: upper, opacity: upper ? upperFloor : 1 })
        }
        const mesh = buildPlate(THREE, plate, mat)
        boxes.add(mesh)
        if (verifyRef.current) {
          verifier.primitive(mesh, VERIFY_ORIGIN,
            `plate:${plate.room_id || 'level'}@${plate.level}`, plateTargets(plate))
        }
      }

      // ── Storey-0 floors (§ A16.9) ───────────────────────────────────
      // `plates[]` carries DECLARED storeys only since E5a; storey 0 has no
      // plate at all. Its height is the terrain (`h_final`) and its material
      // is the layer bake, and what the payload still ships is the SHAPE:
      // `floor_plan`, one hull per level-0 room, in the same scene frame the
      // plates and the boundary use. They are surfaces, not bodies — no
      // thickness, both sides, and under the same "Walls & floor" switch and
      // level solo the plates answer to.
      if (visibleLevel(0)) {
        for (const floor of sc.floor_plan) {
          if (floor.polygon_world.length < 3) continue
          // THE ROOM STANDS ON PAINTED WATER (W1 § 6). What marks it is the
          // derived reference `map_water`, and nothing else: the per-room
          // water numbers are deleted and `water_level_effective` never
          // travels in a floor-plan entry any more — reading that was a dead
          // branch that had silently stopped colouring any room at all.
          const mapWater = readMapWater(floor)
          // WHICH SURFACE THE ROOM WEARS. Its own floor kind, and for a water
          // room the WATER AREA's kind: such a room names no floor of its own
          // (the sanitizer strips a water floor kind at the write path), so
          // the ground it stands on is the one the map paints there.
          //
          // AN EMPTY KIND IS STILL NOT A FALLBACK. A zone that names no floor
          // and lies on no water lets the terrain through, and the bake paints
          // nothing there either — so neither does the preview. Painting
          // `floor_color` here would invent a surface the world does not have.
          const floorKind = floor.floor_kind || mapWater?.kind || ''
          if (!floorKind) continue
          const info = ensureSurfaceTex(floorKind)
          const kindMat = surfaceListRef.current.map
            .get(floorKind)?.material ?? null
          // What water needs is VIEW STATE, not a second surface: it blends
          // and it writes no depth (§ G4 — the bed under it has to show
          // through its shore, and two fragments of one sheet must not cull
          // each other). No plane is laid over the polygon either; that would
          // be the same mirror drawn twice, coplanar with itself.
          const water = mapWater !== null
          const look = { material: kindMat, side: THREE.DoubleSide,
            ...(water ? { transparent: true, opacity: 0.85,
                          depthWrite: false } : {}) }
          let mat: Material
          if (info?.tex) {
            const tile = info.sizeM * kFac
            const maps = cloneSurfaceTextures(info, 1 / tile)
            mat = surfaceMaterial(THREE, { ...look, ...maps })
          } else {
            mat = surfaceMaterial(THREE, { ...look, color: floorColor })
          }
          // Geometry through the SHARED routine, from a flat stand-in plate:
          // the polygon rule lives in @anima/scene-render and is not written
          // a second time here.
          //
          // THE HEIGHT: y = 0, and NO absolute world y is read here at all.
          // Everything in this preview — plates, walls, models, the stage —
          // is SCENE-FRAME metres around the anchor pin, whose zero IS the
          // location's own ground (the plateau the bake stamps under a built
          // plot, § G5). The preview knows no world datum for the plot, so it
          // has nothing to subtract. Since W1 the mirror of a water room is
          // not the room's business either: it belongs to the painted AREA,
          // which carries a whole PROFILE (a tilted plane on a river), and
          // reproducing that here would be a second sampler next to the one in
          // @anima/scene-render. The sheet stays on the ground datum.
          const spec: ScenePlate = {
            level: 0,
            outline: floor.polygon_world,
            // A storey-0 room floor is never cut: a flight opens the floor it
            // ARRIVES on, and storey 0 has no plate in the payload at all —
            // this stand-in is drawn from `floor_plan`, which states hulls.
            holes: [],
            top_y: 0,
            thickness: 0,
            opacity_role: 'ground',
            room_id: floor.room_id,
            texture_kind: floorKind,
          }
          boxes.add(buildPlate(THREE, spec, mat))
        }
      }

      // Wall segments. Doors/passages are already gaps, a window arrives as
      // sill + head + its own glass entry, a door as its two cheeks + lintel +
      // its own LEAF entry — one box each.
      for (const wall of sc.walls) {
        if (!visibleLevel(wall.level)) continue
        // A leaf whose hole a DOOR PROP fills is not drawn (v5) — the prop IS
        // the door. The entry stays in the payload for the Blender exterior
        // render, which builds its facade from `walls`.
        if (wall.door_prop || wall.window_model) continue
        const len = wallLength(wall)
        if (len < 1e-4) continue
        const upper = wall.opacity_role === 'upper'
        let mat: Material
        // World size of one texture tile; 0 = untextured, nothing to tile.
        // BoxGeometry normalises the uvs of EVERY face to 0..1, so the tiling
        // has to go into the geometry (buildWall) — a repeat on the material
        // is computed from the broad wall face and would crush the texture on
        // every jamb, reveal and sill of a door or window.
        let tileM = 0
        if (wall.glass) {
          mat = new THREE.MeshStandardMaterial({
            color: glassColor, transparent: true, opacity: glassOpacity,
          })
        } else if (wall.leaf) {
          mat = new THREE.MeshStandardMaterial({
            color: doorColor, roughness: 0.75,
          })
        } else {
          const info = wall.texture_kind ? ensureSurfaceTex(wall.texture_kind) : null
          const kindMat = wall.texture_kind
            ? surfaceListRef.current.map.get(wall.texture_kind)?.material ?? null : null
          if (info?.tex) {
            tileM = info.sizeM * kFac
            // Still one clone per wall: the uv scale differs per segment, and a
            // shared texture would have every mesh fight over its filtering.
            const maps = cloneSurfaceTextures(info)
            mat = surfaceMaterial(THREE, { material: kindMat, ...maps,
              transparent: upper, opacity: upper ? upperWall : 1 })
          } else {
            mat = surfaceMaterial(THREE, { material: kindMat, color: wallColor,
              transparent: upper, opacity: upper ? upperWall : 1 })
          }
        }
        const box = buildWall(THREE, wall, mat, tileM)
        boxes.add(box)
        // Camera culling with the DELIVERED normal — a wall whose outside
        // faces the camera hides so the interior stays visible. A PANE is not
        // part of that facade: a window's glass and a door's leaf fill a hole
        // instead of enclosing a room, so their normals decide nothing.
        if (!wall.glass && !wall.leaf) {
          wallCullRef.current.push({ mesh: box,
            mx: (wall.from[0] + wall.to[0]) / 2,
            mz: (wall.from[1] + wall.to[1]) / 2,
            nx: wall.outward_normal[0], nz: wall.outward_normal[1] })
        }
        if (verifyRef.current) {
          verifier.primitive(box, VERIFY_ORIGIN,
            `wall:${wall.room_id || 'contour'}@${wall.level}`, wallTargets(wall))
        }
      }
    }

    // Extras (elevator shaft/glass/pads/cabin, staircases): typed boxes,
    // centre + size, straight from the payload.
    //
    // WHAT A SOLO VIEW SHOWS. The elevator shaft spans every level at once, so
    // it has nothing to say in a single-storey view and stays out of it. A
    // STAIRCASE is the opposite: it belongs to exactly two storeys and is the
    // thing one checks a storey plan for — does the flight land where the
    // upper floor expects it? Soloing a level used to hide it completely,
    // because the whole extras loop hung on `solo === null`. A flight is drawn
    // whenever it TOUCHES the soloed storey: a step spans from its own level
    // to the one above, a pad sits on the level it is stamped with.
    if (sc) {
      for (const extra of sc.extras) {
        const stair = extra.kind.startsWith('stair_')
        if (solo !== null) {
          if (!stair) continue
          const lv = extra.level ?? 0
          // A pad sits on ONE storey; every other piece of a flight (tread,
          // riser, stringer) spans from its own storey to the one above.
          const touches = extra.kind === 'stair_pad'
            ? lv === solo : (lv === solo || lv + 1 === solo)
          if (!touches) continue
        }
        const glass = extra.kind.endsWith('_glass')
        // TEXTURE (v13): an extra with a `texture_kind` tiles it like a wall
        // — the same clone-per-mesh and the same uv scaling `buildWall` gets.
        const texInfo = !glass && extra.texture_kind
          ? ensureSurfaceTex(extra.texture_kind) : null
        let tileM = 0
        let mat: Material
        if (texInfo?.tex) {
          tileM = texInfo.sizeM * kFac
          const maps = cloneSurfaceTextures(texInfo)
          const cabin = extra.kind === 'elevator_cabin'
          mat = surfaceMaterial(THREE, {
            material: surfaceListRef.current.map.get(extra.texture_kind!)?.material ?? null,
            ...maps, transparent: cabin,
            opacity: cabin ? sc.style.elevator_cabin_opacity : 1 })
        } else if (glass) {
          mat = new THREE.MeshStandardMaterial({
              color: glassColor, transparent: true,
              opacity: sc.style.elevator_glass_opacity })
        } else {
          mat = new THREE.MeshStandardMaterial({
              // Masonry, not machinery: a staircase takes the payload's own
              // stair colour, so it never reads as part of the elevator.
              color: hex(stair
                ? sc.style.stair_color
                : extra.kind === 'elevator_pad'
                  ? sc.style.elevator_pad_color
                  : extra.kind === 'elevator_cabin'
                    ? sc.style.elevator_cabin_color
                    : sc.style.elevator_frame_color,
                stair ? 0x8a7a66 : 0x6d7681),
              // 1.0 is the MeshStandardMaterial default — the elevator boxes
              // keep exactly the look they had.
              roughness: stair ? 0.9 : 1,
              transparent: extra.kind === 'elevator_cabin',
              opacity: extra.kind === 'elevator_cabin'
                ? sc.style.elevator_cabin_opacity : 1 })
        }
        boxes.add(buildExtra(THREE, extra, mat, tileM))
      }
    }

    // Height scale (drop 2026-07-17): a vertical metre ruler with 1-m ticks
    // at the south-west corner plus a storey line per level at level × lh —
    // whether the storey height fits the building model is visible at a
    // glance. The ruler is in WORLD metres, same basis as the client.
    {
      const lo = Math.min(0, ...usedLevels)
      const hi = Math.max(0, ...usedLevels)
      // Anchored mode: the ruler counts REAL metres (one tick = kFac world
      // units) — the admin thinks in real sizes, and the shell top lands
      // exactly on its declared height_m label.
      const unit = kFac
      const topWorld = Math.max((hi + 1) * lhEff, buildingTopY, lhEff)
      const bottomY = Math.min(0, Math.floor((lo * lhEff) / unit))
      const topY = Math.ceil(topWorld / unit)
      const rx = stage[0] - PLATE_M / 2 - 0.7
      const rz = stage[1] + PLATE_M / 2 + 0.7
      const rulerMat = new THREE.LineBasicMaterial({ color: 0xc9d1d9 })
      boxes.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(rx, bottomY * unit, rz), new THREE.Vector3(rx, topY * unit, rz),
      ]), rulerMat))
      const labelEvery = topY - bottomY > 14 ? 5 : 1
      for (let yi = bottomY; yi <= topY; yi++) {
        const y = yi * unit
        const len = yi % 5 === 0 ? 0.3 : 0.16
        boxes.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([
          new THREE.Vector3(rx - len, y, rz), new THREE.Vector3(rx + len, y, rz),
        ]), rulerMat))
        if (yi !== 0 && yi % labelEvery === 0) {
          const spr = labelSprite(`ruler|${yi}`, 64, 32, (cctx) => {
            cctx.font = '600 20px sans-serif'
            cctx.textAlign = 'center'
            cctx.textBaseline = 'middle'
            cctx.shadowColor = 'rgba(0,0,0,0.9)'
            cctx.shadowBlur = 4
            cctx.fillStyle = '#c9d1d9'
            cctx.fillText(`${yi}`, 32, 16)
          })
          spr.scale.set(0.6, 0.3, 1)
          spr.position.set(rx - 0.55, y, rz)
          boxes.add(spr)
        }
      }
      // Storey lines around the reference square at every level plate
      // (ground level 0 is the plate itself).
      const storeyMat = new THREE.LineBasicMaterial({
        color: 0x8b949e, transparent: true, opacity: 0.45,
      })
      const hp = PLATE_M / 2
      const sx = stage[0]
      const sz = stage[1]
      for (let lv = lo; lv <= hi + 1; lv++) {
        const y = lv * lhEff
        if (Math.abs(y) < 1e-6) continue
        boxes.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([
          new THREE.Vector3(sx - hp, y, sz - hp), new THREE.Vector3(sx + hp, y, sz - hp),
          new THREE.Vector3(sx + hp, y, sz + hp), new THREE.Vector3(sx - hp, y, sz + hp),
          new THREE.Vector3(sx - hp, y, sz - hp),
        ]), storeyMat))
      }

      // Comparison figure at the ruler: the test figure at exactly
      // figures.base_height_m_world, standing on the ground next to the
      // metre scale — storey height vs. figure height at a glance. Facing 45
      // = north-east, i.e. towards the plate.
      placeFigure({ x: rx + 0.55, y: 0, z: rz - 0.35, facing: 45 })
    }

    // ── Reference sizes for the metre dials (measureKit) ────────────────
    // No number in real metres without something human beside it; which
    // ruler shows follows the field the cursor sits in.
    disposeAids(aidsRef.current)
    aidsRef.current = buildMeasureAids(THREE, {
      measure: measureRef.current,
      extentM: PLATE_M,
      k: kFac,
      planWidthM: map3dRef.current?.plan_width_m || 0,
      storeyWorld: lhEff,
      storeyRealM: kFac > 0 ? lhEff / kFac : lhEff,
      figureHeightWorld: figBase,
      modelWidthM: sc?.models.find((m) => m.role === 'building')?.max_m,
      modelBottomY: sc?.models.find((m) => m.role === 'building')?.bottom_y,
      walkYWorld: sc?.models.find((m) => m.role === 'building')?.walk_y_world,
      levels: usedLevels,
      words: { ground: t('Level 0'), walk: t('Ground'), of: t('of') },
    })
    boxes.add(aidsRef.current)

    // Verify report (§ B5a): machine-readable, deviations one by one with
    // actual/target. The console table is the one that travels between
    // sessions; the overlay is just the hint that it is there.
    if (verifyRef.current) {
      if (verifier.rows.length) {
        console.warn(`[verify] ${verifier.rows.length} deviation(s) > ${VERIFY_EPS} m `
          + `in ${verifier.checked} checked numbers`)
        console.table(verifier.rows)
      } else {
        console.info(`[verify] ${verifier.checked} numbers checked, `
          + `no deviation > ${VERIFY_EPS} m`)
      }
      if (verifyNotes.length) console.info(`[verify] ${verifyNotes.join(' · ')}`)
      setVerifyReport({ checked: verifier.checked, rows: verifier.rows,
                        notes: verifyNotes })
    } else {
      setVerifyReport(null)
    }

    // Triangle budget of the WHOLE location as built (plates, walls, models,
    // scattered copies, placeholders) — everything the rebuild put into
    // `boxes`. This is the number the frame rate rides on: a scattered prop
    // shares its geometry between clones, but every clone is its own draw
    // call and its triangles render each frame.
    {
      let tris = 0
      let meshes = 0
      boxes.traverse((o) => {
        const mesh = o as Mesh
        if (!mesh.isMesh || mesh.visible === false) return
        const g = mesh.geometry as { index?: { count: number } | null
          attributes?: { position?: { count: number } } } | undefined
        const n = g?.index ? g.index.count : g?.attributes?.position?.count || 0
        if (n > 0) {
          tris += Math.round(n / 3)
          meshes += 1
        }
      })
      const modelCount = (sc?.models || []).length
      setBudget({ tris, meshes, models: modelCount })
    }

    // Free cached labels / pictures this rebuild no longer shows (renames
    // while typing, a removed poster). The old scene content is already gone.
    for (const [key, mat] of labelCacheRef.current) {
      if (labelUsed.has(key)) continue
      mat.map?.dispose()
      mat.dispose()
      labelCacheRef.current.delete(key)
    }
    for (const [url, entry] of slotTexRef.current) {
      if (slotTexUsed.has(url)) continue
      entry.tex.dispose()
      slotTexRef.current.delete(url)
    }
  }
  rebuildRef.current = rebuild

  useEffect(() => {
    let disposed = false
    let cleanup: (() => void) | undefined
    setLoading(true)
    setError('')

    ;(async () => {
      try {
        const THREE = await import('three')
        const mount = mountRef.current
        if (!mount || disposed) return

        const width = mount.clientWidth || 320
        const scene = new THREE.Scene()
        scene.background = null
        // Contract camera (Kamera & Maussteuerung): FOV 45, near 0.5, far 800.
        const camera = new THREE.PerspectiveCamera(45, width / height, 0.5, 800)
        const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
        // Per-material clipping planes — the prop depth cut (§ B2 addendum
        // 2026-08-23). The 3D client's engine sets the same flag; without it
        // three ignores `Material.clippingPlanes` and only ONE of the two
        // renderers would cut, which is the drift § B5 exists to prevent.
        renderer.localClippingEnabled = true
        // Pixel ratio 1 on purpose: a HiDPI screen would quadruple the fill
        // cost of a canvas whose job is checking placement, not detail.
        renderer.setPixelRatio(1)
        renderer.setSize(width, height)
        mount.appendChild(renderer.domElement)

        const disposers: Array<() => void> = []
        cleanup = () => {
          for (const d of disposers.splice(0).reverse()) {
            try { d() } catch { /* teardown is best-effort */ }
          }
        }
        disposers.push(() => {
          renderer.dispose()
          if (renderer.domElement.parentNode === mount) {
            mount.removeChild(renderer.domElement)
          }
        })

        scene.add(new THREE.AmbientLight(0xffffff, 1.6))
        scene.add(new THREE.HemisphereLight(0xffffff, 0x666666, 2.0))
        const key = new THREE.DirectionalLight(0xffffff, 2.0)
        key.position.set(6, 10, 6)
        scene.add(key)

        // ── Camera rig per the client contract (schnittstellen-3d.md →
        // "Kamera & Maussteuerung") — the preview feels identical to the
        // game client. Orbit around a ground target: dist 2.5..150, pitch
        // coupled to zoom (18°..62° base + free offset −35..35, clamped
        // 8..85), dist/yaw exponentially smoothed (~8/s).
        const cam = {
          target: new THREE.Vector3(0, 0, 0),
          dist: 14, distGoal: 14,
          yaw: 0.6, yawGoal: 0.6,
          pitchOffset: 0,
        }
        const applyCamera = () => {
          const tNorm = Math.sqrt(Math.max(0, (cam.dist - 2.5) / (150 - 2.5)))
          const basePitch = 18 + (62 - 18) * tNorm
          const pitch = ((Math.min(85, Math.max(8, basePitch + cam.pitchOffset))) * Math.PI) / 180
          camera.position.set(
            cam.target.x + Math.sin(cam.yaw) * Math.cos(pitch) * cam.dist,
            cam.target.y + Math.sin(pitch) * cam.dist,
            cam.target.z + Math.cos(cam.yaw) * Math.cos(pitch) * cam.dist,
          )
          camera.lookAt(cam.target)
        }

        // ── Frames ON DEMAND ──────────────────────────────────────────────
        // Nothing in this scene moves by itself (static water, posed figures,
        // no mirror pass), so a frame is drawn only when something asks for
        // one: camera input, a rebuild, a texture landing, a resize. While
        // dist/yaw still ease towards their goals the frame asks for the next
        // one itself; once both are within epsilon they snap and it stops.
        // Out of view / hidden tab = no frame at all (`visibleRef`).
        let raf = 0
        // Timestamp of the previous frame of the CURRENT burst (0 = idle).
        // The first frame of a burst takes one nominal 60 Hz step, so a long
        // idle gap never reads as a huge dt that snaps the eased camera.
        let lastTs = 0
        const frame = (now: number) => {
          raf = 0
          if (!visibleRef.current) { lastTs = 0; return }
          const delta = lastTs ? Math.min((now - lastTs) / 1000, 0.1) : 1 / 60
          lastTs = now
          // Contract smoothing: dist/yaw approach their goals with
          // 1 − exp(−8·dt) per frame.
          const k = 1 - Math.exp(-8 * delta)
          cam.dist += (cam.distGoal - cam.dist) * k
          cam.yaw += (cam.yawGoal - cam.yaw) * k
          const easing = Math.abs(cam.distGoal - cam.dist) > 1e-3 * cam.distGoal
            || Math.abs(cam.yawGoal - cam.yaw) > 1e-4
          if (!easing) {
            cam.dist = cam.distGoal
            cam.yaw = cam.yawGoal
          }
          applyCamera()
          // Recipe camera culling: hide a wall piece whose OUTSIDE faces
          // the camera — the interior stays visible despite the walls.
          for (const w of wallCullRef.current) {
            w.mesh.visible =
              (camera.position.x - w.mx) * w.nx + (camera.position.z - w.mz) * w.nz <= 0
          }
          renderer.render(scene, camera)
          if (easing) raf = requestAnimationFrame(frame)
          else lastTs = 0
        }
        const requestRender = () => {
          if (raf || !visibleRef.current) return
          raf = requestAnimationFrame(frame)
        }
        renderReqRef.current = requestRender
        disposers.push(() => {
          cancelAnimationFrame(raf)
          raf = 0
          renderReqRef.current = null
        })

        const groundPoint = (clientX: number, clientY: number) => {
          const rect = renderer.domElement.getBoundingClientRect()
          const ndc = new THREE.Vector2(
            ((clientX - rect.left) / rect.width) * 2 - 1,
            -((clientY - rect.top) / rect.height) * 2 + 1,
          )
          const ray = new THREE.Raycaster()
          ray.setFromCamera(ndc, camera)
          const p = new THREE.Vector3()
          return ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), 0), p)
            ? p.clone() : null
        }
        const dragRefLocal: {
          mode: '' | 'pan' | 'rotate'
          startGround: InstanceType<typeof THREE.Vector3> | null
          lastX: number
          lastY: number
        } = { mode: '', startGround: null, lastX: 0, lastY: 0 }
        renderer.domElement.style.touchAction = 'none'
        const onPointerDown = (e: PointerEvent) => {
          renderer.domElement.setPointerCapture(e.pointerId)
          if (e.button === 0 && !e.shiftKey && !e.ctrlKey && !e.altKey) {
            // Left drag = ground-anchored pan: the pressed ground point
            // stays under the cursor.
            dragRefLocal.mode = 'pan'
            dragRefLocal.startGround = groundPoint(e.clientX, e.clientY)
          } else {
            // Middle/right or modifier+left = rotate/tilt.
            dragRefLocal.mode = 'rotate'
          }
          dragRefLocal.lastX = e.clientX
          dragRefLocal.lastY = e.clientY
        }
        const onPointerMove = (e: PointerEvent) => {
          if (!dragRefLocal.mode) return
          if (dragRefLocal.mode === 'pan') {
            const g = groundPoint(e.clientX, e.clientY)
            if (g && dragRefLocal.startGround) {
              cam.target.add(dragRefLocal.startGround.clone().sub(g))
              applyCamera()
              requestRender()
            }
          } else {
            const dx = e.clientX - dragRefLocal.lastX
            const dy = e.clientY - dragRefLocal.lastY
            cam.yawGoal -= dx * 0.005
            cam.pitchOffset = Math.min(35, Math.max(-35, cam.pitchOffset + dy * 0.25))
            requestRender()
          }
          dragRefLocal.lastX = e.clientX
          dragRefLocal.lastY = e.clientY
        }
        const onPointerUp = (e: PointerEvent) => {
          dragRefLocal.mode = ''
          dragRefLocal.startGround = null
          try { renderer.domElement.releasePointerCapture(e.pointerId) } catch { /* released */ }
        }
        const onWheel = (e: WheelEvent) => {
          e.preventDefault()
          const cursor = groundPoint(e.clientX, e.clientY)
          const old = cam.distGoal
          cam.distGoal = Math.min(150, Math.max(2.5, old * Math.exp(e.deltaY * 0.0012)))
          // Zooming IN pulls the target toward the ground point under the
          // cursor (contract: lerp by 1 − distNew/distOld).
          if (cursor && cam.distGoal < old) {
            cam.target.lerp(cursor, 1 - cam.distGoal / old)
          }
          requestRender()
        }
        const onContext = (e: Event) => e.preventDefault()
        renderer.domElement.addEventListener('pointerdown', onPointerDown)
        renderer.domElement.addEventListener('pointermove', onPointerMove)
        renderer.domElement.addEventListener('pointerup', onPointerUp)
        renderer.domElement.addEventListener('pointercancel', onPointerUp)
        renderer.domElement.addEventListener('wheel', onWheel, { passive: false })
        renderer.domElement.addEventListener('contextmenu', onContext)
        disposers.push(() => {
          renderer.domElement.removeEventListener('pointerdown', onPointerDown)
          renderer.domElement.removeEventListener('pointermove', onPointerMove)
          renderer.domElement.removeEventListener('pointerup', onPointerUp)
          renderer.domElement.removeEventListener('pointercancel', onPointerUp)
          renderer.domElement.removeEventListener('wheel', onWheel)
          renderer.domElement.removeEventListener('contextmenu', onContext)
        })

        // Ground plate = the location's reference square, plus outline. Built
        // as a 1 × 1 plane and SCALED to `extent_m` on every rebuild — the
        // square is a per-location dial now, not a constant.
        //
        // IT IS AN AID, NOT A BODY, and since E5a it lies in the very plane
        // the storey-0 floors do (both at y = 0 — there is one ground now).
        // Two opaque coplanar meshes are the z-fight this whole rebuild
        // exists to end, and the fix is not a bias ladder but the honest
        // statement of what the square is: it writes no depth and is drawn
        // first (`renderOrder`), so everything real — floors, walls, props —
        // paints over it at any distance without a single offset constant.
        const groundGeo = new THREE.PlaneGeometry(1, 1)
        const ground = new THREE.Mesh(
          groundGeo,
          new THREE.MeshBasicMaterial({ color: 0x2e3742, depthWrite: false }),
        )
        ground.rotation.x = -Math.PI / 2
        ground.renderOrder = -1
        scene.add(ground)
        const outline = new THREE.LineSegments(
          new THREE.EdgesGeometry(groundGeo),
          new THREE.LineBasicMaterial({ color: 0x58a6ff }),
        )
        outline.rotation.x = -Math.PI / 2
        outline.position.y = 0.01
        scene.add(outline)
        squareRef.current = [ground, outline]

        const boxes = new THREE.Group()
        scene.add(boxes)
        disposers.push(() => {
          const disposeSafe = (o: Object3D) => {
            if (o.userData.__noDispose) {
              disposeClipMaterials(o); disposeCutMaterials(o); return
            }
            const mesh = o as Mesh
            mesh.geometry?.dispose?.()
            const m = mesh.material as Material | Material[] | undefined
            if (!o.userData.__sharedMaterial) {
              if (Array.isArray(m)) m.forEach((x) => x.dispose?.())
              else m?.dispose?.()
            }
            for (const c of o.children) disposeSafe(c)
          }
          disposeSafe(scene)
        })

        const { clone: skclone } = await import('three/examples/jsm/utils/SkeletonUtils.js')
        handleRef.current = { THREE, boxes, skclone, ground }
        disposers.push(() => { handleRef.current = null })
        // The first build runs right here (no frame of waiting); if the
        // canvas is out of view it stays dirty until it comes into view.
        rebuildDirtyRef.current = true
        flushRebuild()

        // Initial framing: distance so the reference square fits comfortably.
        const ext0 = sceneRef.current?.extent_m || DEFAULT_EXTENT_M
        cam.dist = cam.distGoal = Math.max(
          6, (ext0 * 1.2 / 2) / Math.tan((Math.PI * camera.fov) / 360) * 1.35)
        applyCamera()

        setLoading(false)
        requestRender()

        // Resizing clears the canvas, so it is one of the frame triggers. The
        // mount's own size is what matters (a panel can resize without the
        // window doing so).
        const onResize = () => {
          const w = mount.clientWidth || width
          camera.aspect = w / height
          camera.updateProjectionMatrix()
          renderer.setSize(w, height)
          requestRender()
        }
        if (typeof ResizeObserver !== 'undefined') {
          const ro = new ResizeObserver(onResize)
          ro.observe(mount)
          disposers.push(() => ro.disconnect())
        } else {
          window.addEventListener('resize', onResize)
          disposers.push(() => window.removeEventListener('resize', onResize))
        }
      } catch (e) {
        cleanup?.()
        if (!disposed) {
          setError((e as Error).message)
          setLoading(false)
        }
      }
    })()

    return () => {
      disposed = true
      cleanup?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height])

  // Dispose the cached model and surface-texture ORIGINALS only on unmount.
  useEffect(() => {
    unmountedRef.current = false
    const cache = cacheRef.current
    const clipCache = clipCacheRef.current
    const slotMats = slotMatsRef.current
    const slotTex = slotTexRef.current
    const labels = labelCacheRef.current
    const surfaceTex = surfaceTexRef.current
    const ownedSurfaceClones = ownedSurfaceClonesRef.current
    return () => {
      unmountedRef.current = true
      const disposeTree = (root: Object3D) => root.traverse((o: Object3D) => {
        const mesh = o as Mesh
        mesh.geometry?.dispose?.()  // shared with the ghost — double dispose is safe
        const m = mesh.material as Material | Material[] | undefined
        if (Array.isArray(m)) m.forEach((x) => x.dispose?.())
        else m?.dispose?.()
      })
      for (const entry of cache.values()) {
        if (entry === 'loading' || entry === 'missing') continue
        disposeTree(entry.obj)
        if (entry.ghost) disposeTree(entry.ghost)
      }
      cache.clear()
      if (figRef.current.obj) disposeTree(figRef.current.obj)
      figRef.current = { status: 'idle' }
      clipCache.clear()
      // The caches that outlive single rebuilds: slot clones of the last
      // build, the slot pictures, the surface textures + their last clones,
      // and the label materials with their canvases.
      for (const m of slotMats.splice(0)) m.dispose()
      for (const entry of slotTex.values()) entry.tex.dispose()
      slotTex.clear()
      for (const tx of ownedSurfaceClones) tx.dispose()
      ownedSurfaceClones.clear()
      for (const entry of surfaceTex.values()) {
        if (entry === 'loading') continue
        entry.tex?.dispose()
        entry.normal?.dispose()
        entry.orm?.dispose()
      }
      surfaceTex.clear()
      for (const mat of labels.values()) {
        mat.map?.dispose()
        mat.dispose()
      }
      labels.clear()
    }
  }, [])

  // Levels that exist in the layout — feeds the exclusive-level buttons.
  const previewLevels = useMemo<number[]>(() => Array.from(new Set(
    rooms.filter((r) => r.layout)
      .map((r) => r.layout!.level || 0))).sort((a, b) => a - b), [rooms])

  // Content rebuild (the scene/renderer stay) on a new RECIPE and on view
  // state — deliberately NOT on `rooms` / `map3d`. Walls, plates, models and
  // markers all come from `scene`, and every draft change produces a new one
  // (useScenePreview, debounced); rebuilding per pointermove of a room drag
  // tore down and re-cloned the whole location for a picture whose walls had
  // not moved yet. The room boxes and labels read the draft through
  // `roomsRef` and so follow at the recipe's pace — together with the walls
  // around them instead of ahead of them. Load completions arrive through
  // `requestRebuild` directly.
  useEffect(() => {
    requestRebuild()
  }, [requestRebuild, showModels, showBuilding, showWalls, soloLevel, lh,
      scene, calibration, previewPose, poseCatalog, verify, measure])

  return (
    <div className="ga-form" style={{ gap: 6 }}>
      {/* Icon toolbar — the toggles/anchors read via tooltip, not label text
          (the plan pane is the busy one, this row stays quiet). */}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <div className="ga-form-section-label" style={{ margin: 0, flex: 1 }}>{t('3D preview')}</div>
        {budget ? (
          <span
            className="ga-hint"
            style={{ fontSize: 11,
              color: budget.tris > 500_000 ? 'var(--danger, #f85149)'
                : budget.tris > 250_000 ? '#d29922' : undefined }}
            title={t('Triangle budget of THIS location as built (models, scattered copies, plates, walls). Guideline: stay under ~250k triangles per location, 500k is where weak clients hurt — scattered props should be lean meshes (2–5k triangles, face count in the mesh dialog), single furniture up to ~20k. Every scattered copy is its own draw call.')}
          >
            △ {budget.tris >= 1000
              ? `${Math.round(budget.tris / 1000)}k` : budget.tris}
            {' · '}{budget.models} {t('models')}
          </span>
        ) : null}
        {rebuildStats ? (
          <span
            className="ga-hint"
            style={{ fontSize: 11 }}
            title={t('Scene rebuilds since the preview opened, and how long the last one took. A rebuild runs when the server sends a new scene recipe, a view switch changes or a model/texture finishes loading — at most once per frame.')}
          >
            ⟳ {rebuildStats.count} · {rebuildStats.ms.toFixed(rebuildStats.ms < 10 ? 1 : 0)} ms
          </span>
        ) : null}
        {previewLevels.length > 1 ? (
          <span style={{ display: 'inline-flex', gap: 2, alignItems: 'center' }}>
            <button
              type="button"
              className={`ga-btn ga-btn-sm${soloLevel === null ? ' ga-btn-primary' : ''}`}
              onClick={() => setSoloLevel(null)}
              title={t('Show all levels.')}
            >
              ∀
            </button>
            {previewLevels.map((lv) => (
              <button
                key={lv}
                type="button"
                className={`ga-btn ga-btn-sm${soloLevel === lv ? ' ga-btn-primary' : ''}`}
                onClick={() => setSoloLevel((cur) => (cur === lv ? null : lv))}
                title={t('Show ONLY level {n} — rooms, plates and walls of the other storeys hide (click again for all).')
                  .replace('{n}', String(lv))}
              >
                {lv}
              </button>
            ))}
          </span>
        ) : null}
        <button
          type="button"
          className={`ga-btn ga-btn-sm${showModels ? ' ga-btn-primary' : ''}`}
          onClick={() => setShowModels((v) => !v)}
          title={t('Real room models — swap the level boxes for the generated room meshes (contract placement).')}
        >
          🛋
        </button>
        <button
          type="button"
          className={`ga-btn ga-btn-sm${showBuilding ? ' ga-btn-primary' : ''}`}
          onClick={() => setShowBuilding((v) => !v)}
          title={t('Building model overlay — ghost the building mesh over the plan (tile fit, metre ruler matches).')}
        >
          🏢
        </button>
        <button
          type="button"
          className={`ga-btn ga-btn-sm${showWalls ? ' ga-btn-primary' : ''}`}
          onClick={() => setShowWalls((v) => !v)}
          title={t('Walls & floor — render the outline floor plates and outer walls exactly like the game client (doors at the ground-floor doorways; walls facing the camera hide). Needs a drawn outline.')}
        >
          🧱
        </button>
        <button
          type="button"
          className={`ga-btn ga-btn-sm${verify ? ' ga-btn-primary' : ''}`}
          onClick={() => setVerify((v) => !v)}
          title={t('Verify — re-measure every placed object and diff it against the scene recipe (tolerance 0.01 m). Deviations land in the browser console as a table with actual/target; that table is the evidence, not a screenshot.')}
        >
          ✓
        </button>
        {/* The plan width is READ-ONLY (contract v6 Nr. 2, closing wave
            2026-08-19): it is the bounding-box width of the DRAWN boundary,
            derived by the server, and a submitted value is ignored. Without
            an outline the location has no width and no area at all — the
            place to fix that is the map tab, not a number field here. */}
        <span className="ga-check-row"
          title={anchorMissing
            ? t('No boundary drawn: this location has a pin but no area anywhere — no ground, no walls, nothing to walk into. Draw its footprint on the map tab (or use "Seed missing boundaries" there).')
            : t('Plan width (m): how wide this location is in REAL metres. DERIVED — the bounding-box width of the drawn boundary, written by the server. It scales nothing (rooms, props and markers carry their own metres); it sizes the loading radius, the viewport and the scene backdrop.')}>
          <span>{anchorMissing ? '⚠' : '📐'}</span>
          <span style={anchorMissing ? { color: '#d29922' } : undefined}>
            {anchorMissing
              ? t('no boundary')
              : fmtM(map3d?.plan_width_m || 0) + ' m'}
          </span>
        </span>
        {onStoreyHeight ? (
          <label className="ga-check-row"
            title={t('Storey height (m): the height of one storey in REAL metres — a normal room is 2.5 to 3. It stacks the floor-plan levels; the world height follows from the plan width like every other length.')}>
            <span>↕</span>
            <input
              className="ga-input"
              type="number"
              min={0.5}
              max={50}
              step={0.1}
              style={{ width: 70 }}
              value={storeyHeightM ?? ''}
              placeholder="3"
              {...bindMeasure('storey')}
              onChange={(e) => {
                const n = parseFloat(e.target.value)
                onStoreyHeight(Number.isFinite(n) && n > 0 ? n : undefined)
              }}
            />
          </label>
        ) : null}
      </div>
      <div style={{ position: 'relative' }}>
        <div
          ref={mountRef}
          style={{
            width: '100%', height, borderRadius: 8,
            border: '1px solid var(--border, #30363d)',
            background: 'rgba(255, 255, 255, 0.04)', overflow: 'hidden',
          }}
        />
        {verifyReport ? (
          <div style={{
            position: 'absolute', left: 8, top: 8, maxWidth: '70%',
            padding: '6px 8px', borderRadius: 6, fontSize: '0.78em',
            background: 'rgba(13,17,23,0.85)', pointerEvents: 'none',
            border: `1px solid ${verifyReport.rows.length ? '#f85149' : '#3fb950'}`,
          }}>
            <div style={{ fontWeight: 600,
              color: verifyReport.rows.length ? '#f85149' : '#3fb950' }}>
              {t('{n} numbers checked, {m} deviations')
                .replace('{n}', String(verifyReport.checked))
                .replace('{m}', String(verifyReport.rows.length))}
            </div>
            {verifyReport.rows.slice(0, 6).map((r, i) => (
              <div key={i} style={{ color: '#f85149', fontFamily: 'monospace' }}>
                {`${r.object} ${r.field}: ${r.actual} ≠ ${r.target} (Δ ${r.delta})`}
              </div>
            ))}
            {verifyReport.rows.length > 6 ? (
              <div style={{ opacity: 0.8 }}>{t('…full table in the console')}</div>
            ) : null}
            {verifyReport.notes.map((n, i) => (
              <div key={`n${i}`} style={{ opacity: 0.8, fontFamily: 'monospace' }}>{n}</div>
            ))}
          </div>
        ) : null}
        {loading || error || sceneError ? (
          <div style={{
            position: 'absolute', inset: 0, display: 'flex', alignItems: 'center',
            justifyContent: 'center', pointerEvents: 'none', fontSize: '0.85em',
            opacity: 0.75, padding: 8, textAlign: 'center',
          }}>
            {error ? `${t('Error')}: ${error}`
              : sceneError
                // The server owns the geometry — without its answer there is
                // nothing to show. No second, locally computed picture.
                ? `${t('Scene recipe unavailable — the preview renders what the server composes. Reload once the backend answers again.')} (${sceneError})`
                : <Loading inline />}
          </div>
        ) : null}
      </div>
      <span className="ga-hint">
        {t('Renders the server-composed scene (POST /play/scene-preview) — the same geometry the 3D client gets; metre ruler + storey lines check the level height against the model.')}
      </span>
    </div>
  )
}
