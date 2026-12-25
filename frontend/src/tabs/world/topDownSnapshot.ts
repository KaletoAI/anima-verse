/**
 * topDownSnapshot — renders the placed room models of ONE level straight from
 * above (orthographic, exactly covering the location's reference square) and
 * returns the image as a data URL. The floor-plan editor lays it BEHIND the
 * room rectangles, so markers can be dropped on actual furniture; the map
 * editor uses the same routine with `solidBuilding` for its roof view, where
 * the picture is the subject and not something to trace over.
 *
 * The camera frame comes from the payload (`extent_m`), NOT from a constant.
 * It used to be a fixed 8 m while a size-1 model spanned 9.2 m, so the
 * building underlay — the very picture the outline is traced over — silently
 * cropped 0.6 m of the model on every side (user finding 2026-07-28).
 *
 * Placement comes from the SERVER's scene payload (`models` specs, contract
 * § B1/B2) through the same shared place() routine as the 3D preview — the
 * underlay therefore matches the preview by construction (finding
 * 2026-07-25: a local legacy fit chain here made the underlay diorama
 * smaller than the preview's real-size one). This module only loads meshes
 * and points the camera.
 *
 * Models are cached per place and room (shared promise — a re-render never
 * re-downloads); the WebGL context is created per snapshot and released
 * immediately (browsers cap live contexts).
 */
import { apiGet } from '../../lib/api'
import type { Mesh, Object3D } from 'three'
import type { SceneModelSpec } from './worldTypes'
import { placeModelSpec } from '@anima/scene-render'
import { propSpriteFieldM } from '../map/propSpriteMath'

interface CachedModel {
  obj: Object3D
  rotation: { x?: number; y?: number; z?: number }
  offsetY: number
  offsetX: number
  offsetZ: number
  /** Declared real-world width of the largest side (metres, 0 = unset). */
  widthM: number
}

const modelCache = new Map<string, Promise<CachedModel | null>>()
/** A room id is unique within its place only. */
const roomKey = (locationId: string, roomId: string) => `${locationId}/${roomId}`

function loadRoomModel(locationId: string, roomId: string): Promise<CachedModel | null> {
  const key = roomKey(locationId, roomId)
  let p = modelCache.get(key)
  if (!p) {
    p = (async () => {
      try {
        const base = `/play/rooms/${encodeURIComponent(roomId)}/model`
        const place = `location_id=${encodeURIComponent(locationId)}`
        const meta = await apiGet<{ format?: string; url?: string
          rotation?: { x?: number; y?: number; z?: number }
          offset_y?: number; offset_x?: number; offset_z?: number
          width_m?: number }>(`${base}/meta?${place}`)
        const fmt = (meta.format || 'glb').toLowerCase()
        if (fmt !== 'glb' && fmt !== 'gltf') return null
        const { createGLTFLoader } = await import('../../lib/gltfLoader')
        const gltf = await createGLTFLoader().loadAsync(meta.url || `${base}?${place}`)
        return { obj: gltf.scene, rotation: meta.rotation || {},
                 offsetY: meta.offset_y || 0,
                 offsetX: meta.offset_x || 0, offsetZ: meta.offset_z || 0,
                 widthM: meta.width_m || 0 }
      } catch {
        return null  // 404 = no model — the room just has no underlay
      }
    })()
    modelCache.set(key, p)
  }
  return p
}

interface BuildingModel {
  obj: Object3D
  rotation: { x?: number; y?: number; z?: number }
  /** Tile-plane shift in world metres (after the yaw): +x east, +z south. */
  offsetX: number
  offsetZ: number
}

const buildingCache = new Map<string, Promise<BuildingModel | null>>()

function loadBuildingModel(locationId: string): Promise<BuildingModel | null> {
  let p = buildingCache.get(locationId)
  if (!p) {
    p = (async () => {
      try {
        const base = `/play/locations/${encodeURIComponent(locationId)}/model`
        const meta = await apiGet<{ format?: string; url?: string
          rotation?: { x?: number; y?: number; z?: number }
          offset_x?: number; offset_z?: number }>(`${base}/meta`)
        const fmt = (meta.format || 'glb').toLowerCase()
        if (fmt !== 'glb' && fmt !== 'gltf') return null
        const { createGLTFLoader } = await import('../../lib/gltfLoader')
        const gltf = await createGLTFLoader().loadAsync(meta.url || base)
        return { obj: gltf.scene, rotation: meta.rotation || {},
                 offsetX: meta.offset_x || 0, offsetZ: meta.offset_z || 0 }
      } catch {
        return null
      }
    })()
    buildingCache.set(locationId, p)
  }
  return p
}

/** Whose model changed: the place's building, or with `roomId` that room of it. */
export interface Model3dChange { locationId: string; roomId?: string }

/** ONE refresh channel for every 3D-model mutation (width, rotation, offset,
 *  walk height, select, delete — from the panel, the adjust strip or the
 *  preview toolbar): invalidates the module caches here and broadcasts
 *  'anima-model3d-changed'. The floor-plan editor and the preview listen and
 *  refetch — everything derived recomputes from fresh metas. */
export function notifyModel3dChanged(detail: Model3dChange) {
  if (detail.roomId) modelCache.delete(roomKey(detail.locationId, detail.roomId))
  else buildingCache.delete(detail.locationId)
  window.dispatchEvent(new CustomEvent('anima-model3d-changed', { detail }))
}

/** Declared width + normalized footprint of a room's ACTIVE model — the
 *  floor-plan editor derives the room-rectangle size from it in anchored
 *  mode (plan_width_m set): long side = width_m / plan_width_m, short side
 *  via the footprint aspect. null = no model. Shares the model cache. */
export async function getRoomModelDims(locationId: string, roomId: string):
    Promise<{ widthM: number; fpX: number; fpZ: number } | null> {
  const entry = await loadRoomModel(locationId, roomId)
  if (!entry) return null
  const THREE = await import('three')
  // Measure AFTER the orientation fix — the raw box belongs to the file, not
  // to the model as it stands. A fix of y = 90° swaps the footprint, and
  // without it the derived room rectangle came out with the wrong aspect
  // (user finding 2026-07-28: "fit to model" ignored a rotated model).
  // The fix is SNAPPED to 90°, the same rule place() measures object sizes
  // by: how big a thing is must not depend on the fine angle.
  const deg = (v?: number) => ((Math.round((v || 0) / 90) * 90) * Math.PI) / 180
  const holder = new THREE.Group()
  holder.add(entry.obj.clone(true))
  holder.rotation.order = 'YXZ'   // same order as place()
  holder.rotation.set(deg(entry.rotation.x), deg(entry.rotation.y),
                      deg(entry.rotation.z))
  holder.updateMatrixWorld(true)
  const size = new THREE.Box3().setFromObject(holder).getSize(new THREE.Vector3())
  const m = Math.max(size.x, size.z) || 1
  return { widthM: entry.widthM, fpX: size.x / m, fpZ: size.z / m }
}

export async function renderTopDownSnapshot(opts: {
  /** The scene payload's `models` specs — the SERVER's placement truth. */
  models: SceneModelSpec[]
  /** The payload's `extent_m`: the world size the image has to cover, so it
   *  lines up pixel-for-pixel with the square the caller draws it into. */
  extentM: number
  /** The place whose rooms are drawn. */
  locationId: string
  /** Centre of that square in LOCAL METRES (contract v6 Nr. 2). A drawn
   *  boundary may sit anywhere around its pin, so the square is centred on the
   *  boundary's bounding box, not on the pin — the caller passes the same
   *  centre it lays the image at. Default (0, 0) = the pin, which is what a
   *  pin-centred plot gives anyway. */
  centerM?: [number, number]
  level: number
  width?: number
  /** Render the room models (the "Models behind the plan" layer). */
  includeRooms?: boolean
  /** Also render the location's BUILDING model (ghosted, per its placement
   *  spec) — for tracing the outline polygon over the real footprint. */
  buildingId?: string
  /** Draw the building OPAQUE instead of ghosted. Default false = the tracing
   *  ghost the floor-plan editor has always laid under its plan.
   *
   *  The ghost is a bad picture of a roof, and for two reasons: at opacity
   *  0.55 it is a pale hint, and with `depthWrite: false` three.js sorts only
   *  per OBJECT — a building exported as ONE mesh (the normal case for a
   *  generated GLB) then draws its triangles in index order, so an interior
   *  face or the underside can paint over the roof. The map's roof view wants
   *  the opposite of a ghost: the real thing, correctly depth-sorted. */
  solidBuilding?: boolean
}): Promise<string | null> {
  const { models, extentM, locationId, level, width = 840, includeRooms = true,
    buildingId, solidBuilding = false, centerM = [0, 0] } = opts
  const roomSpecs = includeRooms
    ? models.filter((m) => m.role === 'room' && m.level === level)
    : []
  const bSpec = buildingId ? models.find((m) => m.role === 'building') : undefined
  const bModel = bSpec && buildingId ? await loadBuildingModel(buildingId) : null
  if (!roomSpecs.length && !bModel) return null
  const entries = await Promise.all(roomSpecs.map((s) => loadRoomModel(locationId, s.id)))
  if (!entries.some(Boolean) && !bModel) return null

  const THREE = await import('three')
  const scene = new THREE.Scene()
  scene.background = null
  // Bright, even light — the underlay is a reference image, not a staging.
  scene.add(new THREE.AmbientLight(0xffffff, 2.4))
  scene.add(new THREE.HemisphereLight(0xffffff, 0x888888, 2.4))

  // Building layer first — half-transparent by default, because there it is a
  // TRACING ghost: the real footprint to draw the outline over, with the rooms
  // staying readable through it. `solidBuilding` turns exactly those three
  // material values around (opaque, depth-writing), and nothing else.
  if (bModel && bSpec) {
    const clone = bModel.obj.clone(true)
    clone.traverse((o: Object3D) => {
      const mesh = o as Mesh
      if (!mesh.isMesh) return
      const src = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material
      const map = (src as { map?: unknown })?.map || null
      mesh.material = new THREE.MeshBasicMaterial({
        map: map as never, color: 0xffffff,
        // With `solidBuilding` false these are literally the old three values
        // (transparent true, opacity 0.55, depthWrite false) — the ghost path
        // is unchanged, not merely equivalent. Depth writing is what makes the
        // solid mode sort a single-mesh building correctly.
        transparent: !solidBuilding,
        opacity: solidBuilding ? 1 : 0.55,
        depthWrite: solidBuilding,
      })
    })
    const g = placeModelSpec(THREE, clone, bSpec)
    // Sink the roof view below the room layer so rooms draw over it.
    const b = new THREE.Box3().setFromObject(g)
    g.position.y -= b.max.y + 0.5
    scene.add(g)
  }

  roomSpecs.forEach((spec, idx) => {
    const entry = entries[idx]
    if (!entry) return
    scene.add(placeModelSpec(THREE, entry.obj, spec))
  })

  // Straight down, up = -Z: image top = plan top, image left = plan left —
  // pixel-aligned with the editor rectangles (both cover the same square).
  const half = (extentM > 0 ? extentM : 10) / 2
  const camera = new THREE.OrthographicCamera(-half, half, half, -half, 0.01, 200)
  camera.position.set(centerM[0], 60, centerM[1])
  camera.up.set(0, 0, -1)
  camera.lookAt(centerM[0], 0, centerM[1])

  const renderer = new THREE.WebGLRenderer({
    antialias: true, alpha: true, preserveDrawingBuffer: true,
  })
  try {
    renderer.setSize(width, width)
    renderer.render(scene, camera)
    return renderer.domElement.toDataURL('image/png')
  } finally {
    // Cached model clones share geometry with the cache — dispose ONLY the
    // GL context, not the scene contents.
    renderer.dispose()
    renderer.forceContextLoss()
  }
}

// ── Prop sprites: ONE top-down picture per mesh URL ─────────────────────────

/** A prop mesh seen straight from above: the picture, and the model's
 *  bounding box at scale 1 in metres — what the map's "Props from above"
 *  layer scales the picture by (`propSpriteMath`). The picture is SQUARE and
 *  holds `propSpriteFieldM(widthM, depthM)` metres on a side, centred on the
 *  box's horizontal centre, with image top = local −z and image right =
 *  local +x — the frame of the roof snapshots above, so the layer turns it
 *  by the one rotation it already knows. */
export interface PropSprite {
  url: string
  widthM: number
  heightM: number
  depthM: number
  /** The box's horizontal CENTRE relative to the file origin, metres at
   *  scale 1. The picture is centred on the box; a placement that stands the
   *  mesh on its ORIGIN (a scatter instance — `ground.ts groundedGeometry`
   *  scales and lifts, never recentres) draws the picture shifted by this,
   *  scaled and turned with the instance (`propSpriteAnchorShift`). A world
   *  prop hangs on the centre (`place()` recentres) and ignores it. */
  cxM: number
  czM: number
}

/** Pixels on a sprite's side. Props are small on the map — a tree at the
 *  zoom gate is a handful of pixels — and the distinct meshes are few, so a
 *  modest picture keeps every render cheap and every data URL short. */
const PROP_SPRITE_PX = 256

/** Rendered or failed, by URL — a failure is cached as `null` too: "asked,
 *  no picture" must not be asked again on every pan. */
const propSpriteDone = new Map<string, PropSprite | null>()
const propSpritePending = new Map<string, Promise<PropSprite | null>>()
/** ONE render at a time, as the roofs do: every render opens a WebGL
 *  context, and two live ones is exactly what the module avoids. A rejected
 *  link must not break the chain for the rest of the session. */
let propSpriteChain: Promise<void> = Promise.resolve()

/** The finished answer for a URL, without asking: the picture, `null` for a
 *  known failure, `undefined` while nothing has been asked or finished. */
export function propSpriteSync(modelUrl: string): PropSprite | null | undefined {
  return propSpriteDone.get(modelUrl)
}

/**
 * The top-down picture of ONE prop mesh, by URL — cached for the session,
 * rendered one at a time.
 *
 * The mesh is taken AS THE FILE STANDS (no orientation fix, no scale): that
 * is what the 3D client instances for a scatter row (`propAssets.loadGlb` +
 * the row's own scale), so the sprite is the very silhouette the world
 * shows. The camera is centred on the box's horizontal centre, which is the
 * point `place()` hangs a placed prop on — a sprite drawn at a world prop's
 * anchor therefore covers the ground the prop covers. A scatter instance
 * stands on the file ORIGIN instead, so the picture's centre offset
 * (`cxM`, `czM`) is handed back for the layer to shift it by.
 */
export function renderPropTopDown(modelUrl: string): Promise<PropSprite | null> {
  const done = propSpriteDone.get(modelUrl)
  if (done !== undefined) return Promise.resolve(done)
  let p = propSpritePending.get(modelUrl)
  if (p) return p
  p = new Promise<PropSprite | null>((resolve) => {
    propSpriteChain = propSpriteChain.then(async () => {
      let sprite: PropSprite | null = null
      try {
        sprite = await renderPropTopDownNow(modelUrl)
      } catch {
        sprite = null
      }
      propSpriteDone.set(modelUrl, sprite)
      propSpritePending.delete(modelUrl)
      resolve(sprite)
    })
  })
  propSpritePending.set(modelUrl, p)
  return p
}

async function renderPropTopDownNow(modelUrl: string): Promise<PropSprite | null> {
  const { createGLTFLoader } = await import('../../lib/gltfLoader')
  const gltf = await createGLTFLoader().loadAsync(modelUrl)
  const THREE = await import('three')
  const obj = gltf.scene
  obj.updateMatrixWorld(true)
  const box = new THREE.Box3().setFromObject(obj)
  const size = box.getSize(new THREE.Vector3())
  const centre = box.getCenter(new THREE.Vector3())
  const fieldM = propSpriteFieldM(size.x, size.z)
  if (!(fieldM > 0) || !(size.y > 0) || !Number.isFinite(size.y)) return null

  const scene = new THREE.Scene()
  scene.background = null
  scene.add(new THREE.AmbientLight(0xffffff, 2.4))
  scene.add(new THREE.HemisphereLight(0xffffff, 0x888888, 2.4))
  scene.add(obj)

  // Straight down, up = -Z: image top = local −z, image right = local +x —
  // the frame of the roof snapshots, and the one the map layer turns.
  const half = fieldM / 2
  const camera = new THREE.OrthographicCamera(-half, half, half, -half, 0.01,
    size.y + 100)
  camera.position.set(centre.x, box.max.y + 50, centre.z)
  camera.up.set(0, 0, -1)
  camera.lookAt(centre.x, box.min.y, centre.z)

  const renderer = new THREE.WebGLRenderer({
    antialias: true, alpha: true, preserveDrawingBuffer: true,
  })
  try {
    renderer.setSize(PROP_SPRITE_PX, PROP_SPRITE_PX)
    renderer.render(scene, camera)
    return {
      url: renderer.domElement.toDataURL('image/png'),
      widthM: size.x, heightM: size.y, depthM: size.z,
      cxM: centre.x, czM: centre.z,
    }
  } finally {
    // Nothing of this mesh is cached — only its picture is — so the geometry
    // and materials go with the context.
    obj.traverse((o: Object3D) => {
      const mesh = o as Mesh
      if (!mesh.isMesh) return
      mesh.geometry?.dispose()
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
      for (const m of mats) {
        const tex = (m as { map?: { dispose?: () => void } })?.map
        tex?.dispose?.()
        m?.dispose?.()
      }
    })
    renderer.dispose()
    renderer.forceContextLoss()
  }
}
