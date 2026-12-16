/**
 * figure.ts — WHERE A FIGURE MEETS A MARKED SURFACE. One rule, three
 * renderers (§ A4 / § A16.9).
 *
 * A marker names the SURFACE: the seat of a bench, the mattress of a bed.
 * WHERE the body touches that surface is a property of the PLACE TYPE, and
 * it is nowhere near the feet — a seated body touches at the buttocks. The
 * scene payload therefore ships `root_offset` beside every marker (world
 * metres: the pose catalog's `groups[group].root_drop × 1.70 m`, computed
 * by the server — the catalog is the ONE source, there is no table here or
 * in the recipe), and the consumer subtracts it:
 *
 *     figure root y = surface y − root drop
 *
 * "Root" is the figure ANCHORED IN ITS BIND POSE — soles on 0, XZ centred —
 * exactly what the game figure (the former browser 3D scene's `Figure`, now
 * `native/Figures/Figure.cs`) does once at mount and never again. That is the whole contract, and it only holds
 * if nobody re-grounds the figure per clip: a `sleep` clip is animated ON A
 * BED and carries the body 0.6 × H over its own root, so dropping the posed
 * body onto the mattress would bury the sleeper by a metre.
 *
 * The CLIP's own hips height is the second, independent term, and it is NOT
 * in `root_offset` — see `clipHipsDrop` below. A renderer that plays clips in
 * place (both admin previews) has to put it back by hand; the 3D client gets
 * it by keeping and rescaling the hips track. Missing it is what drew a
 * seated figure 0.43 m over its chair in the prop viewer until 2026-08-29.
 *
 * WHY THIS LIVES HERE (finding 2026-08-21). The rule existed three times:
 *
 *   * the browser 3D scene (deleted in plan E3) — bind anchor,
 *     `y_world − root_offset`. Correct.
 *   * the admin floor-plan preview — the same, but derived by accident: it
 *     grounded on `Box3.setFromObject` of the POSED figure, and that box
 *     ignores skinning, so it silently returned the bind box.
 *   * the admin prop viewer — its own law: anchor the HIPS BONE minus
 *     0.03 × H, read off the "posed skeleton". But every clip is played in
 *     place (the Mixamo hips POSITION track is dropped — it is in
 *     centimetres), so the hips joint never moves vertically and that
 *     reading is one constant for every clip alike: measured on the project's
 *     reference figure, 0.9288 m at H = 1.70 m, whatever is playing. Against the payload's own
 *     numbers that put the seated figure 0.395 m too low, the sleeper
 *     0.144 m too high and a lying figure 0.842 m too low — the sit case is
 *     what the user saw as "the figure is not where I put the marker".
 *
 * So: the drop comes from the DATA — the payload's `root_offset`, or for a
 * viewer with no payload (the prop tab renders one prop, not a scene) the
 * catalog group's `root_drop` × its figure height, fetched by the caller —
 * and the anchor is the bind pose. No renderer measures a pose to decide a
 * height, and none carries a kind → drop table of its own (the shadow copy
 * that lived here was deleted 2026-08-28: it had already drifted from the
 * catalog's groups).
 */
import type { Box3, BufferGeometry, Object3D } from 'three'
import { footPoseRest } from './footPose'
import type { FootPose } from './footPose'
import { normBoneName } from './clipRetarget'

/** The figure of this contract: 1.70 m, everywhere and always (§ A3). */
export const FIGURE_HEIGHT_M = 1.7

/** Absolute clip corrections for the 1.70 m reference figure, never baked into tracks. */
export type ClipHeightOffsetsCm = Partial<Record<'ground' | 'seat' | 'lie', number>>

/** Whole-clip [side, forward] centimetres: absolute distance, independent of figure height. */
export type ClipShiftCm = readonly [number, number]

/** Horizontal correction rotated by placement yaw, never by lean or baked angles. */
export function clipShiftM(shift?: ClipShiftCm | null, yaw = 0): { x: number; z: number } {
  const side = typeof shift?.[0] === 'number' && Number.isFinite(shift[0]) ? shift[0] / 100 : 0
  const forward = typeof shift?.[1] === 'number' && Number.isFinite(shift[1]) ? shift[1] / 100 : 0
  return { x: side * Math.cos(yaw) + forward * Math.sin(yaw),
    z: -side * Math.sin(yaw) + forward * Math.cos(yaw) }
}

/** Standing, unknown and unmarked places all use the ground calibration. */
export function clipHeightGroup(group?: string | null): 'ground' | 'seat' | 'lie' {
  return group === 'seat' || group === 'lie' ? group : 'ground'
}

export function clipHeightOffsetM(offsets: ClipHeightOffsetsCm | null | undefined,
                                  group?: string | null,
                                  figureHeight = FIGURE_HEIGHT_M): number {
  const cm = offsets?.[clipHeightGroup(group)]
  return typeof cm === 'number' && Number.isFinite(cm)
    ? cm / 100 * figureHeight / FIGURE_HEIGHT_M : 0
}

/**
 * The y a figure's bind-pose root sits at, for a marker naming `surfaceY`.
 *
 * `rootOffset` is the ONLY input: the scene payload's own `root_offset`
 * (already the group's share × the figure height, in the caller's unit), or
 * what a payload-less viewer computed from the catalog group. Absent or
 * not a number = 0, the root on the surface — a standing spot, or a marker
 * whose group the caller does not know yet.
 */
export function figureRootY(surfaceY: number, rootOffset?: number | null): number {
  const drop = typeof rootOffset === 'number' && Number.isFinite(rootOffset) ? rootOffset : 0
  return surfaceY - drop
}

/**
 * The standing hips height a clip is played at, in the CLIP's own units
 * (Mixamo centimetres) — the median of |y| over the `…hips….position` track,
 * or `null` when the clip has no such track at all.
 *
 * The same measurement `adaptExternalClips` of the former browser 3D scene
 * took (`hipMedian` there; ported as `native/Figures/ClipLibrary.cs`), deliberately to the letter: the median, not the mean
 * and not the maximum — a single mis-scaled export once became the reference
 * and pushed EVERY figure into the ground (finding 2026-07-26). Admin and
 * client must read the same number off the same file, so this rule exists
 * once and both call it.
 *
 * `null` is not zero: a clip without the track carries no height information,
 * and a zero would read as "hips on the floor".
 */
export function hipsTrackMedian(clip: { tracks: readonly { name: string; values: ArrayLike<number> }[] } | null | undefined): number | null {
  const ys: number[] = []
  for (const track of clip?.tracks || []) {
    if (!track.name.endsWith('.position')) continue
    if (!/hips\./i.test(track.name.replace(/^mixamorig:?/i, ''))) continue
    const values = track.values as ArrayLike<number>
    for (let i = 1; i < values.length; i += 3) ys.push(Math.abs(values[i]))
  }
  if (!ys.length) return null
  ys.sort((a, b) => a - b)
  return ys[Math.floor(ys.length / 2)]
}

/**
 * World height of a rig's hips bone in its REST pose, in the rig's own units
 * — `undefined` when it has no hips bone. Read off the reference rig
 * (`/assets/animation-rig`, `shared/models/rig/reference.fbx`) this is the
 * `rigHips` input of `standingHipsRef`.
 */
export function rigHipsHeight(THREE: typeof import('three'),
                              rig: Object3D): number | undefined {
  rig.updateMatrixWorld(true)
  let hips: Object3D | undefined
  rig.traverse((o) => {
    if (!hips && (o as { isBone?: boolean }).isBone && /hips$/.test(normBoneName(o.name))) hips = o
  })
  return hips ? hips.getWorldPosition(new THREE.Vector3()).y : undefined
}

/**
 * The STANDING reference of a clip library: the hips height, in the clips'
 * own units, at which a clip stands straight-legged on the floor.
 *
 * A clip's hips track is in the units of the rig it was retargeted onto
 * (every import drives its take onto `shared/models/rig/reference.fbx`). A
 * hips height equal to that rig's REST hips height is the straight-legged
 * stance, so it is the standing reference: a clip then reproduces its own
 * feet exactly. The idle clip's median stands 2.6 % lower (bent knees) and
 * lifted every figure ~2.85 cm; it is only the fallback when no rig is served.
 *
 * `rig` when `rigHips` is finite and > 0; else `idle` when `idleMedian` is;
 * else `{ ref: null, source: 'none' }` — `clipHipsDrop` reads a null
 * reference as "nothing to put back".
 */
export function standingHipsRef(rigHips: number | null | undefined,
                                idleMedian: number | null | undefined
): { ref: number | null; source: 'rig' | 'idle' | 'none' } {
  const usable = (v: number | null | undefined): v is number =>
    typeof v === 'number' && Number.isFinite(v) && v > 0
  if (usable(rigHips)) return { ref: rigHips, source: 'rig' }
  if (usable(idleMedian)) return { ref: idleMedian, source: 'idle' }
  return { ref: null, source: 'none' }
}

/**
 * How far a figure playing this clip has to SINK so its hips end up where the
 * clip puts them — in the unit `hipsBindY` is given in (mesh units, metres).
 *
 *     drop = hipsBindY × (1 − hipsMedian / standRef)
 *
 * WHY THIS IS NEEDED AT ALL. Every renderer here drops the Mixamo hips
 * POSITION track before playing a clip: it is in centimetres and would fling
 * the body a hundred metres sideways ("play in place"). But that track is not
 * only locomotion — it also carries the clip's OWN hips HEIGHT, and that is
 * real information: a sit clip holds the hips at 62 cm where an idle clip
 * holds them at 110. Drop the track and every pose is drawn at the same bind
 * height, so a seated figure floats 0.43 m over its chair.
 *
 * `figureRootY` does NOT cover this. It places the figure's bind-pose ROOT
 * relative to the marked surface (the place type's share, from the catalog);
 * this is the second, independent term, and it belongs to the CLIP. The 3D
 * client gets it by KEEPING the hips track and rescaling it against the same
 * standing reference (`figures.adaptExternalClips`); a renderer that plays in
 * place instead subtracts this drop once, which comes to the same height.
 *
 * `standRef` is `standingHipsRef(...).ref` — what a STANDING actor's hips
 * measure in the clip library's units: the reference rig's REST hips height,
 * the idle clip's median only when no rig is served. A clip at exactly that
 * height yields 0 (nothing to put back), a sleep clip animated ON a bed yields
 * a NEGATIVE drop and must: it is played above its own standing hips.
 *
 * Any missing or unusable input (no bind height, no track, no reference,
 * a zero reference) = 0, never a NaN into a position.
 */
export function clipHipsDrop(hipsBindY?: number | null,
                             hipsMedian?: number | null,
                             standRef?: number | null): number {
  const ok = (v?: number | null): v is number =>
    typeof v === 'number' && Number.isFinite(v)
  if (!ok(hipsBindY) || !ok(hipsMedian) || !ok(standRef) || standRef <= 0) return 0
  return hipsBindY * (1 - hipsMedian / standRef)
}

/**
 * A GARMENT node of a character GLB (docs/schnittstellen-3d.md § A3a): an
 * extra skinned mesh on skin 0 — hair today — that the server grafts onto
 * the body. Marked by the node extras `garment = {kind, item_id, fsig}`
 * (three's GLTFLoader puts node extras into `userData`), named
 * `garment_<kind>_<item>`; the name prefix is the fallback for a pipeline
 * that drops extras.
 */
export function isGarmentNode(o: Object3D): boolean {
  const g = (o.userData as { garment?: unknown } | undefined)?.garment
  return (!!g && typeof g === 'object') || o.name.startsWith('garment_')
}

/**
 * Whether `o` lies INSIDE a garment subtree — itself or an ancestor is a
 * garment node. three hangs a multi-primitive garment as a Group carrying the
 * extras with plain meshes under it, so the mesh alone does not say it.
 * A garment brings its own material (card hair: vertex colours, double-sided,
 * no texture, § A3a): a renderer that swaps a model's materials for a
 * separate texture leaves these meshes alone.
 */
export function inGarment(o: Object3D): boolean {
  for (let n: Object3D | null = o; n; n = n.parent) if (isGarmentNode(n)) return true
  return false
}

/** A204: drawn after every opaque figure part (the body, the opaque pieces). */
export const SHEER_RENDER_ORDER = 2

/**
 * A204: a see-through template piece (chiffon). The server grafts it with
 * glTF alphaMode BLEND, double-sided, base-colour alpha = its opacity and
 * `extras.anima_sheer` (GLTFLoader: `userData`) — `app/core/garment_template
 * .material_overrides`. GLTFLoader already makes BLEND transparent without a
 * depth write; this pins the rest for every renderer so the body and an inner
 * piece show through it: transparent, no depth write (else the sheer layer
 * would cut what lies behind it out of the depth buffer), both sides, and a
 * render order after the opaque parts. `doubleSide` is three's `DoubleSide`
 * (passed in: the package never imports three). Returns how many meshes it
 * marked.
 */
export function prepareSheerPieces(root: Object3D, doubleSide: number): number {
  let marked = 0
  root.traverse((o: Object3D) => {
    const mesh = o as Object3D & { isMesh?: boolean; material?: unknown }
    if (!mesh.isMesh || !mesh.material) return
    const mats = (Array.isArray(mesh.material) ? mesh.material : [mesh.material]) as Array<{
      userData?: Record<string, unknown>; transparent: boolean; depthWrite: boolean; side: number
      opacity: number; needsUpdate: boolean }>
    let sheer = false
    for (const m of mats) {
      if (m.userData?.anima_sheer !== true) continue
      sheer = true
      m.transparent = true
      m.depthWrite = false
      m.side = doubleSide
      const opacity = Number(m.userData.opacity)
      if (Number.isFinite(opacity) && opacity > 0 && opacity <= 1) m.opacity = opacity
      m.needsUpdate = true
    }
    if (sheer) {
      o.renderOrder = SHEER_RENDER_ORDER
      marked += 1
    }
  })
  return marked
}

/** A214: the fabric whose surface asks for an environment reflection (`garment_template.LEATHER_SURFACES`). */
export const GLOSSY_FABRICS = ['leather_glossy']
/**
 * A214: how strongly a glossy piece reflects the environment (1.0 washed the leather colour out: median luminance
 * 40 -> 97 on a brown skirt). Round 2026-11-25: 0.5 -> 0.3 with the softer leather coat ("looks like glass").
 */
export const GLOSSY_ENV_INTENSITY = 0.3
/**
 * Round 2026-11-25 (Glut's scale pieces): a metal surface (`piece_material.PRESETS["metal"]`, marked
 * `extras.explicit_metallic`) has no diffuse colour — without an environment it shows black between the light's
 * highlights. It reflects the same neutral environment at full strength: what a metal shows IS its reflection.
 */
export const METAL_ENV_INTENSITY = 1.0

/** Whether a figure material is a metal surface (`extras.explicit_metallic`, kept metallic by the viewers). */
export function isMetalPiece(userData: Record<string, unknown> | undefined): boolean {
  return userData?.explicit_metallic === true
}

/**
 * A214: a glossy leather piece (clear coat over a mid base roughness, `app/core/garment_template
 * .material_overrides`, `extras.anima_material` = the fabric) and — round 2026-11-25 — a metal piece
 * (`isMetalPiece`). Under direct lights alone a clear coat is a few pixel-sized highlights and a metal is dark;
 * with an environment map the whole surface reflects. `env` is the renderer's neutral environment (null: nothing
 * changes). Only these pieces get it — the body and every other piece keep their look. `intensity` is the glossy
 * leather's; a metal takes `METAL_ENV_INTENSITY`. Returns how many materials it set.
 */
export function prepareGlossyPieces(root: Object3D, env: unknown, intensity = GLOSSY_ENV_INTENSITY): number {
  if (!env) return 0
  let marked = 0
  root.traverse((o: Object3D) => {
    const mesh = o as Object3D & { isMesh?: boolean; material?: unknown }
    if (!mesh.isMesh || !mesh.material) return
    const mats = (Array.isArray(mesh.material) ? mesh.material : [mesh.material]) as Array<{
      userData?: Record<string, unknown>; envMap?: unknown; envMapIntensity?: number; needsUpdate: boolean }>
    for (const m of mats) {
      const metal = isMetalPiece(m.userData)
      if (!metal && !GLOSSY_FABRICS.includes(String(m.userData?.anima_material ?? ''))) continue
      m.envMap = env
      m.envMapIntensity = metal ? METAL_ENV_INTENSITY : intensity
      m.needsUpdate = true
      marked += 1
    }
  })
  return marked
}

/** The anisotropic filtering a figure's textures ask for (capped by the GPU's maximum). */
export const FIGURE_ANISOTROPY = 16

/**
 * Every texture of a figure filtered anisotropically. GLTFLoader leaves three's default anisotropy 1, so a
 * trilinear filter picks the mip level by the LONGER screen footprint axis and blurs the shorter one by the same
 * factor. A fitted template piece is UV-mapped by its bounding box (``garment_template_fitted``: x and z of the box
 * scaled independently), so its texel rate differs per direction — measured on a pair of gloves: 5197 texels/m
 * across the arm, 291 along it (ratio ~20); a bra: 3718 vs 1165. At 300 screen px/m anisotropy 1 samples the
 * gloves at mip 4.1 (291 / 17 = 17 texels per metre along the arm), 16x at mip 0.1 (~270). `maxAnisotropy` is the
 * renderer's `capabilities.getMaxAnisotropy()`; the value set is min(FIGURE_ANISOTROPY, maxAnisotropy) and never
 * lowers a texture's own. A render-target texture (the environment `prepareGlossyPieces` put on a glossy piece) is
 * skipped: the renderer draws it, it has nothing to upload, and `needsUpdate` on it makes three's upload throw
 * inside the frame. Returns how many textures it raised.
 */
export function prepareFigureTextures(root: Object3D, maxAnisotropy: number): number {
  const want = Math.max(1, Math.min(FIGURE_ANISOTROPY, Math.floor(Number(maxAnisotropy) || 1)))
  const seen = new Set<unknown>()
  let raised = 0
  root.traverse((o: Object3D) => {
    const mesh = o as Object3D & { isMesh?: boolean; material?: unknown }
    if (!mesh.isMesh || !mesh.material) return
    const mats = (Array.isArray(mesh.material) ? mesh.material : [mesh.material]) as Array<Record<string, unknown>>
    for (const m of mats) {
      for (const value of Object.values(m)) {
        const tex = value as { isTexture?: boolean; isRenderTargetTexture?: boolean; anisotropy?: number;
          image?: unknown; needsUpdate?: boolean } | null
        if (!tex || typeof tex !== 'object' || tex.isTexture !== true || seen.has(tex)) continue
        if (tex.isRenderTargetTexture === true) continue
        seen.add(tex)
        if ((tex.anisotropy ?? 1) >= want) continue
        tex.anisotropy = want
        // three applies the filter at upload: a texture already on the GPU is uploaded again
        if (tex.image) tex.needsUpdate = true
        raised += 1
      }
    }
  })
  return raised
}

/**
 * The FIGURE's box: `Box3.setFromObject(root)` over everything EXCEPT
 * garment subtrees. A garment is not the figure — hair standing 8 cm over
 * the crown must not make a 1.70 m body 1.78 m tall, and with it every
 * height derived from the box (the figure scale, the clip height offsets,
 * the gait amplitude). Without a garment the result IS `setFromObject`
 * (same call), so nothing changes for any other model. Each object is
 * measured the way `Box3.expandByObject` measures it (its own or its
 * geometry's bounding box in world space; a skinned mesh's own box).
 */
export function figureBox(THREE: typeof import('three'), root: Object3D,
                          footPose?: FootPose | null): Box3 {
  // The SHOD figure's box is the BARE body's, shipped in the record
  // (`footPoseRest`, Task 20b): the loaded body is cut under the shoe and
  // its own box would float the floor. In the frame `root` is measured in.
  const shipped = footPoseRest(THREE, footPose, root)
  if (shipped) {
    root.updateWorldMatrix(true, false)
    return shipped.box.applyMatrix4(root.matrixWorld)
  }
  let garments = false
  root.traverse((o) => { if (isGarmentNode(o)) garments = true })
  const box = new THREE.Box3()
  if (!garments) return box.setFromObject(root)
  const part = new THREE.Box3()
  const expand = (o: Object3D) => {
    if (isGarmentNode(o)) return
    o.updateWorldMatrix(false, false)
    const mesh = o as Object3D & {
      geometry?: BufferGeometry
      boundingBox?: Box3 | null
      computeBoundingBox?: () => void
    }
    if (mesh.geometry !== undefined) {
      if (mesh.boundingBox !== undefined) {
        if (mesh.boundingBox === null) mesh.computeBoundingBox?.()
        if (mesh.boundingBox) part.copy(mesh.boundingBox)
        else part.makeEmpty()
      } else {
        if (mesh.geometry.boundingBox === null) mesh.geometry.computeBoundingBox()
        part.copy(mesh.geometry.boundingBox!)
      }
      part.applyMatrix4(o.matrixWorld)
      box.union(part)
    }
    for (const child of o.children) expand(child)
  }
  expand(root)
  return box
}

/**
 * Scale a figure to `figureHeight` and anchor it in its BIND POSE: soles on
 * y = 0, XZ centred on the origin. Returns the scale factor applied. The
 * box is the FIGURE's (`figureBox`): garments do not count.
 *
 * CALL THIS BEFORE THE CLIP IS PLAYED. The measurement is deliberately
 * `Box3.setFromObject`, which reads the geometry's bind bounding box and not
 * the skinned pose — but relying on that side effect is how the floor-plan
 * preview came to have the right answer for the wrong reason, so the order is
 * part of the contract instead.
 *
 * `pivot` is the group the figure hangs in, including any up-axis fix; its
 * scale and position are OWNED by this routine.
 */
export function anchorFigureBind(THREE: typeof import('three'),
                                 pivot: Object3D,
                                 figureHeight: number,
                                 footPose?: FootPose | null): number {
  pivot.scale.setScalar(1)
  pivot.position.set(0, 0, 0)
  pivot.updateMatrixWorld(true)
  const box = figureBox(THREE, pivot, footPose)
  const size = box.getSize(new THREE.Vector3())
  const centre = box.getCenter(new THREE.Vector3())
  const k = figureHeight / (size.y || 1)
  pivot.scale.setScalar(k)
  pivot.position.set(-centre.x * k, -box.min.y * k, -centre.z * k)
  pivot.updateMatrixWorld(true)
  return k
}
