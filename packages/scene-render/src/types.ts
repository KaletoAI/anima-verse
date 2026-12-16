/**
 * The scene payload of the contract (§ B1) — ONE set of types for both
 * renderers. Its counterpart on the server side: `app/core/scene_recipe.py`.
 *
 * Merged out of `frontend/src/tabs/world/worldTypes.ts` (admin) and
 * `hud/src/api.ts` (client). Both described the same payload but had
 * drifted apart in three places; this is how that was settled:
 *
 *   - `SceneStyle.elevator_*`: the admin had them REQUIRED, the client
 *     optional. Optional wins — the server sends them only for a scene that
 *     has a lift at all. The admin callers already had fallbacks; now the
 *     type says so too.
 *   - `SceneRoom.openings`: the admin had them required and described through
 *     its editor type `RoomOpening`, the client as an optional
 *     `ApiOpening[]`. Optional wins for the same reason; the editor type
 *     stays in the admin, because it carries PLAN fractions for drawing and
 *     has no business here.
 *   - `openings[].type`: the admin narrowed it to 'door'|'window'|'passage',
 *     the client left `string` open. Open wins — the contract calls the
 *     vocabulary expressly extensible.
 *
 * `Array<[number, number]>` and `[number, number][]` are the same type; the
 * short spelling is used throughout.
 */

/** Floor plate: the contour plate of a declared storey, or the floor of one
 *  room on it. `thickness` 0 = a bare texture surface without a body
 *  (outdoor rooms, § A5). */
export interface ScenePlate {
  level: number
  outline: [number, number][]
  /** THE OPENINGS CUT INTO THIS PLATE — one closed ring each, in the same
   *  local metres as `outline`, and ALWAYS present (usually empty).
   *
   *  The only source today is a staircase: a flight opens the floor it
   *  ARRIVES on, over its whole run plus its head pad (`stairs`, contract
   *  addendum "Treppen v2"). A renderer owes the hole TWO duties, and they
   *  are two different code paths:
   *    - it is DRAWN — the shape is triangulated with the ring taken out of
   *      it (`buildPlate`), so one sees the flight through the ceiling;
   *    - it is WALKED — a point inside a ring is not on this plate, so the
   *      height under it falls through to the storey below or the terrain
   *      (`recipeFloorAt` in the client).
   *
   *  EVERY RING LIES INSIDE THE OUTLINE — the SERVER clips a flight that
   *  reaches past the plate's edge to the contour (`_plate_holes`), so no
   *  consumer has to. That is not a nicety: a ring crossing the outline makes
   *  the shape SELF-INTERSECT, and the plate then spills BEYOND its own
   *  contour instead of merely losing the overlap (measured: an 8 × 6 m plate
   *  with a ring 2 m past its east edge triangulates to 82 m² over a box
   *  x 0…10). */
  holes: [number, number][][]
  top_y: number
  thickness: number
  texture_kind?: string
  opacity_role: 'ground' | 'upper'
  room_id?: string
}

/**
 * ONE FLIGHT OF STAIRS AS DATA (§ B1 `stairs`, addendum "Treppen v2").
 *
 * A flight spans exactly ONE storey (`to_level === from_level + 1`), and it
 * arrives in the payload three times over: as the `stair_tread` /
 * `stair_riser` / `stair_stringer` / `stair_pad` boxes in `extras`, as the hole it cuts into the floor above
 * (`plates[].holes`), and as this block. THE BLOCK IS THE ONE A CONSUMER
 * READS: the run, the step count, the two landings and the floor the flight
 * eats are numbers here, so neither renderer measures a staircase back out of
 * its own mesh and the plan preview stops re-deriving the server's formula.
 *
 * Everything is in the scene frame (local metres around the anchor pin), like
 * every other coordinate of this payload.
 */
export interface SceneStairs {
  /** Position in the location's `map3d.stairs` list — the same number the
   *  `stair` field of the pieces in `extras` carries. It groups ONE payload
   *  and is not a saved identity. */
  id: number
  from_level: number
  to_level: number
  /** THE FOOT OF THE RUN: where the first tread begins. The foot LANDING
   *  (`foot`) lies a pad's half plus a gap behind it. */
  at: [number, number]
  /** Climb direction, one of 0/90/180/270 — 0 points +z, 90 points +x. */
  dir_deg: number
  /** Floor the run itself covers, `steps × tread_m`. */
  run_m: number
  /** The climb of the WHOLE flight (the gap between the two storey floors).
   *  The rise PER STEP is `rise_m / steps`. */
  rise_m: number
  steps: number
  tread_m: number
  width_m: number
  /** WHERE ONE STANDS at the lower end: the foot pad's centre, y = that
   *  storey's floor plus the prop clearance. It is the finished standing
   *  height — a renderer adds nothing of its own to it. */
  foot: [number, number, number]
  /** The same at the upper end, on `to_level`. */
  head: [number, number, number]
  /** The `width_m × run_m` rectangle from `at` along the climb, COUNTER-
   *  CLOCKWISE in map view — a plan SYMBOL, not a hole: it lacks the head
   *  pad and it winds the other way round than a stored outline. Whoever
   *  needs the opening takes `plates[].holes`. */
  footprint: [number, number][]
}

/**
 * ONE STOREY-0 ROOM AS DATA — what replaced the storey-0 plates ("Ein Boden"
 * E5a, § A16.9).
 *
 * Storey 0 draws no plate any more: its height is the terrain (`h_final`) and
 * its material is the layer bake. What a consumer still needs is the SHAPE, so
 * the polygons travel as data — which is what they always were.
 *
 * `polygon_world` is the room hull in the SCENE FRAME (local metres around the
 * anchor pin), like every other coordinate of this payload. `floor_kind` is
 * what the ground WEARS there, the empty string for a zone that names none.
 * `closed` tells a room from an open zone (§ A5).
 *
 * THERE ARE NO HEIGHTS IN IT, on purpose: a consumer asks the height sampler at
 * the point it is really placing something — never a plate, never a ray. Since
 * W1 there is no exception either: the last absolute y in this payload
 * (`water_level_effective`) went with the room water it described.
 *
 * A ROOM HAS NO WATER OF ITS OWN ANY MORE (W1 § 6). Where a room's hull lies
 * (by area, strictly more than half) inside a painted water area, the entry
 * carries `map_water` — a REFERENCE, derived at compose time and never stored,
 * so it cannot hang. It says: the MAP paints the ground here, this room does
 * not. Room semantics (membership, perception, spots, centres) are untouched by
 * it, and a renderer draws no floor surface of its own for such a room — which
 * for storey 0 is nothing new, since E5a took the plates away from every room.
 */
export interface SceneFloor {
  room_id: string
  polygon_world: [number, number][]
  floor_kind: string
  closed: boolean
  /** The painted water area this room's floor lies in, or absent. */
  map_water?: { area_id: string; kind: string }
}

/** One wall piece — already split around every door and window. A piece is
 *  NOT necessarily a full-height run: `base_y` + `height` describe it on their
 *  own, and a band hanging in the wall is the normal case — a window's sill
 *  below and head above, its glass band as its own entry with `glass`, and
 *  since 2026-08-25 the LINTEL over a door, which starts at the doorway's
 *  `base_y + height_m`. `outward_normal` points away from the enclosed room
 *  (view-direction culling). */
export interface SceneWall {
  level: number
  from: [number, number]
  to: [number, number]
  base_y: number
  height: number
  thickness: number
  texture_kind?: string
  glass?: boolean
  /** The DOOR LEAF filling a door's clear opening (2026-08-25) — the door's
   *  counterpart to a window's glass pane: same thin body in the same hole,
   *  but opaque and dark (`style.door_color`). It is drawn, it is EXCLUDED
   *  from the facade culling exactly like a pane (a facade that hides must
   *  not leave its doors hanging in the air), and it bars nothing — one walks
   *  THROUGH a door, so 2D colliders skip it like a `lintel`. */
  leaf?: boolean
  /** A DOOR PROP fills this leaf's hole (v5) — a renderer SKIPS drawing this
   *  piece, because the prop in `models[]` (`measure: 'fit'`, with `door`) is
   *  the door now. The entry itself stays in the payload on purpose: the
   *  Blender exterior render builds its facade from `walls` and would lose
   *  the door's prism with it (user decision 2026-08-27). Only ever set
   *  together with `leaf`. */
  door_prop?: boolean
  window_model?: boolean
  /** This piece hangs over a WALKABLE gap (a door or passage). It is drawn
   *  like any other wall, but it bars nothing in a floor plan — whoever
   *  derives 2D colliders from `walls` skips it. */
  lintel?: boolean
  opacity_role: 'ground' | 'upper'
  room_id?: string
  outward_normal: [number, number]
}

/** Typed box primitive (elevator: shaft/glass/pad/cabin; staircase:
 *  tread/riser/stringer/pad) — centre plus size, finished in world metres. */
export interface SceneExtra {
  kind: string
  center: [number, number, number]
  /** The box's OWN extent — before `rotation`, if it has one. */
  size: [number, number, number]
  /** Which side: a glass pane's compass side, a stringer's `left`/`right`
   *  (looking up the flight). */
  side?: string
  level?: number
  /** XYZ Euler in DEGREES about the centre (v13) — today only the stair
   *  STRINGER carries one (pitched by the flight's angle). Absent = axis
   *  aligned. */
  rotation?: [number, number, number]
  /** Surface-texture kind to tile the box with (v13) — a flight's own
   *  (`map3d.stairs[i].texture_kind`) on all its pieces, the elevator's
   *  opaque parts' (`map3d.elevator_kind`); never on glass. Tiled exactly like
   *  a wall (`applyWorldScaleWallUVs`); absent = the `style` colour. */
  texture_kind?: string
  /** Index of the staircase this piece belongs to (`stair_*`), i.e. its
   *  position in the location's `map3d.stairs` list. It GROUPS the pieces of
   *  ONE payload — foot pad, head pad, treads, risers and stringers — and
   *  nothing more: the index is not stable across saves, so it must never be
   *  kept as an identity beyond the payload it arrived in. */
  stair?: number
  /** Which end of a staircase a `stair_pad` marks: `foot` = lower landing on
   *  `level`, `head` = upper landing on `level`. The pad's TOP face is the
   *  floor of that storey. */
  end?: 'foot' | 'head'
}

/** Resolution tiers of a mesh, in FALLBACK order (§ B1 variants). The server
 *  only delivers the tiers that really exist. */
export const MODEL_TIERS = ['full', 'low'] as const
export type ModelTier = (typeof MODEL_TIERS)[number]

/** URL of the wanted tier, else the best one present ('' = no mesh). ONE rule
 *  for both renderers: a missing low variant must never make an object
 *  disappear, and no renderer invents logic of its own for that. */
export function pickVariant(
  variants: Record<string, string> | undefined,
  tier: string = 'full',
): string {
  if (!variants) return ''
  const order = [tier, ...MODEL_TIERS, ...Object.keys(variants)]
  for (const t of order) {
    const url = variants[t]
    if (url) return url
  }
  return ''
}

/** URL of the mesh THIS placement shows — model variant first, resolution tier
 *  second (§ B2 addendum, E2.3).
 *
 *  THE place where a prop with several variants becomes one file, and for both
 *  renderers alike: from `model_variants` the map at index `variant` is taken,
 *  and from that the tier as ever (`pickVariant`). Without `model_variants` the
 *  result is character for character the old `pickVariant(spec.variants, tier)`
 *  — a prop with one variant notices nothing of the list.
 *
 *  The index is taken MODULO, not clamped: the number of variants moves when
 *  the admin adds or deletes a mesh, and a placement must not disappear over
 *  that. */
export function pickModelVariant(
  spec: Pick<SceneModelSpec, 'variants' | 'model_variants' | 'variant'>,
  tier: string = 'full',
): string {
  const list = spec.model_variants
  if (!Array.isArray(list) || list.length === 0) return pickVariant(spec.variants, tier)
  const n = list.length
  const raw = Number(spec.variant)
  const i = Number.isFinite(raw) ? ((raw % n) + n) % n : 0
  return pickVariant(list[i] || spec.variants, tier)
}

/** A model's baked walkable surface (spec-surface-height § 4/6): a lattice in
 *  the model's OWN frame after the orientation fix. `values[j*cols+i]` is the
 *  walkable height of node (i, j) in whole centimetres over `box_min[1]`, or
 *  null where nothing faces up. `box_min/box_max` = the hull under the exact
 *  fix (three's Box3.setFromObject measure), `extent_snapped` = the hull size
 *  under the fix rounded to 90° — what `max_m` is divided by. */
export interface SceneSurface {
  step: number
  origin: [number, number]
  cols: number
  rows: number
  values: (number | null)[]
  box_min: [number, number, number]
  box_max: [number, number, number]
  extent_snapped: [number, number, number]
}

/** Composed placement-relative light and its rendering parameters: `offset_m`/`height_m` are the ONE lamp
 *  (the mean of the points), `points` the flames — one halo each (scene v23). */
export interface ScenePropLight {
  color: string
  intensity: number
  range_m: number
  flicker: 'none' | 'candle' | 'fire'
  when: 'always' | 'night'
  glow_m: number
  offset_m: [number, number]
  height_m: number
  points: { offset_m: [number, number]; height_m: number }[]
}

/** Composed model-water polygons in tile-local metres, before terrain lift. */
export interface ScenePropWater {
  regions: {
    outline: [number, number][]
    holes: [number, number][][]
    /** Tile-local metres, before the storey terrain lift. */
    y: number
    bed_y: number
    tint: string
    opacity: number
    swim_from_m: number
  }[]
}

/** ONE placement spec for building, room diorama and prop alike — the food of
 *  the contract's single place() routine (§ B2). */
export interface SceneModelSpec {
  water?: ScenePropWater
  light?: ScenePropLight
  role: 'building' | 'room' | 'prop'
  /** Building spec only: what the model IS. `shell` = a building that stands
   *  on the ground and fades out like a roof when zooming in; `ground` = an
   *  area location whose model IS the ground — it stays standing and gets
   *  holes (cutouts). The client used to guess this from `cutouts.length` and
   *  got it wrong for areas without a floor plan (2026-07-28).
   *  `shell_area` (v5.2, plan-area-detail-scenes.md) = an area location in
   *  detail mode: ANCHORED like `ground` (walking surface on storey 0), but it
   *  fades out on zoom-in like `shell` — the detail scene lies underneath. */
  display?: 'shell' | 'ground' | 'shell_area'
  /** Building spec only: the model is ONLY THE ROOF (addendum 2026-08-20,
   *  docs/llm-blender-models.md) — built parametrically over the outline,
   *  without walls. A renderer that builds a far-view shell of its own from the
   *  § B primitives LEAVES IT STANDING and puts this model on top of it;
   *  without the flag a building model replaces the shell as before. Absent =
   *  false = the model IS the building. */
  roof_only?: boolean
  /** Generated plan hull stays visible and opens through storey cutouts. */
  plan_hull?: boolean
  id: string
  /** ETag endpoints per resolution tier (`full` = modelled quality, `low` =
   *  far-view mesh; a missing tier is absent from the object). EMPTY = no mesh
   *  (then placeholder_dims). A consumer takes the wanted tier and otherwise
   *  the best one present — `pickVariant()` does exactly that, and both
   *  renderers use it (plan-3d-lod-und-betreten.md, 2026-08-03). */
  variants: Partial<Record<ModelTier, string>> & Record<string, string>
  /** Props with SEVERAL model variants (E2.3, § B2 addendum): one tier map per
   *  ACTIVE variant, in the prop's own order. Element 0 IS `variants` — the
   *  primary variant. Absent means the prop has exactly one variant; only a
   *  prop with more than one sends it. Do not touch it without `variant`:
   *  which variant THIS placement shows is stated there and is decided by the
   *  server. */
  model_variants?: (Partial<Record<ModelTier, string>> & Record<string, string>)[]
  /** Index into `model_variants` for THIS placement (absent = 0 = primary).
   *  The server resolves it — for scattered copies with the one formula
   *  `(scatter_seed + instance) mod count`, otherwise from the placement
   *  itself. No renderer rolls a die here: the same copy shows the same mesh in
   *  both renderers. */
  variant?: number
  /** Stable semantic identity of this authored prop placement; never infer it
   *  from a mesh id, numeric variant index or transform. Scatter has no target. */
  placement_id?: string
  variant_uid?: string
  /** Revision against which the offered action was checked by Core. */
  definition_revision?: string
  room_id?: string
  level: number
  /** Orientation fix, Euler 'YXZ' in degrees — BEFORE measuring. Yaw on the
   *  outside, tilt/roll in the already turned frame (2026-07-28). */
  fix_euler: { x: number; y: number; z: number }
  yaw_deg: number
  /** Target extent in WORLD metres. ONE factor on all three axes
   *  (2026-07-28): `s = max_m / measured extent`. There is no mode left in
   *  which Y scales differently from XZ. Since v6 Nr. 3 the value is EVERYWHERE
   *  a declared real width (`width_m`) — for a building/an area the boundary
   *  width stands in for it, see `width_estimated`. */
  max_m?: number
  /** What is measured: `yawed_xz` = the largest XZ side of the TURNED box
   *  (location models have to fit their plot even when set at an angle),
   *  `xz` = the largest XZ side of the fixed box (dioramas: width_m is a
   *  floor-plan width), `xyz` = the largest edge of all (props) — those three
   *  scale UNIFORMLY to `max_m`.
   *  `fit` (v5) is the ONE exception and belongs to a DOOR PROP: it is fitted
   *  into the hole it fills (`size_m`), x to the width and y to the height,
   *  z with the same factor as x so the leaf keeps its depth proportion.
   *  A `fit` spec carries no `max_m` — the opening is the ruler. */
  measure: 'yawed_xz' | 'xz' | 'xyz' | 'fit'
  /** `fit` only: [width, height] of the opening in world metres — the CLEAR
   *  gap of the doorway, so a frame that is 5 cm too narrow cannot leave a
   *  lit gap in a wall. */
  size_m?: [number, number]
  /** A prop that IS a door (v5). `opening` indexes `doorways[]`, `hinge` says
   *  which end of the opening the `anchor` sits on — and the anchor is that
   *  HINGE EDGE, not the middle, so a renderer swings the leaf by rotating
   *  the placed group about its own origin. `swing` is the sign of that
   *  rotation for OPENING outward (away from the room the hole was cut out
   *  of): +1 for a left hinge, −1 for a right one. How far and when it opens
   *  is view state and stays per app.
   *
   *  `leaf_bbox` (spec-picture-props.md § 6, D7): the box of the prop's
   *  `leaf` NODE — the door leaf Blender cut out of the frame — in RAW y-up
   *  model metres, before the fit scaling `place()` applies; absent when the
   *  mesh has no such node (then the whole group swings). WHERE the pivot
   *  goes is `leafPivot` of this package and nowhere else (ruling R13): the
   *  rule is stated in the FIXED frame — x = min, y = min, z = centre of the
   *  box rotated by `fix_euler`, because `place()` seats a fit model on its
   *  −x edge after the orientation fix and the server turns a right-hinged
   *  door 180° about that same edge — and mapped back through the fix, since
   *  the pivot has to be inserted beside the leaf node in RAW coordinates.
   *  With `fix_euler` 0 that is exactly (min.x, min.y, centre z) and a +y
   *  axis, the old R12 wording. NOT the wall piece `leaf` above (the flat
   *  panel in a door hole): that one is a wall, this one is a node inside
   *  the prop model. */
  door?: { opening: number; hinge: 'left' | 'right'; swing: 1 | -1
           leaf_bbox?: { min: [number, number, number]
                         max: [number, number, number] } }
  /** Same meaning and same space as `door.leaf_bbox` — the box of the mesh's
   *  `leaf` node in RAW y-up model metres — but stated on the PLACEMENT spec
   *  itself, so a prop whose mesh has a leaf node reports it whether or not
   *  the placement fills a doorway. It carries no swing order: a renderer
   *  that swings leaves reads `door` (opening, hinge, sign) and nothing here. */
  leaf_bbox?: { min: [number, number, number]
                max: [number, number, number] }
  anchor: [number, number]
  bottom_y: number
  /** Placeholder box (already world metres) for a missing/mesh-less prop */
  placeholder_dims?: { w: number; d: number; h: number }
  /** Rooms, opt-in per room (layout.clip_model): hull polygon in WORLD
   *  coordinates around the tile centre (max. 32 points, = the floor plate's
   *  contour). Everything outside is discarded — a real-size diorama may stick
   *  out over its floor plan, only the part inside the room stays visible. */
  clip_outline?: [number, number][]
  /** Absolute height at which a figure stands ON this model — in the diorama
   *  (§ B6 no. 7) as on an area location. With `display: 'ground'` it is the
   *  anchor at the same time: the model hangs as far below this height as its
   *  walking surface lies above its bottom edge. */
  walk_y_world?: number
  /** The baked surface (v6). A room spec carries it once its model is baked;
   *  a prop spec only when the prop is `walkable`. Read by `surfaceHeightAt`
   *  — rung 0 of the walking height, above the `walk_y_world` declaration. */
  surface?: SceneSurface
  /** Prop spec only (v6): the prop carries the `walkable` tag, so figures may
   *  stand on it. Without it a prop ships no surface. */
  walkable?: boolean
  /** Models without a calibrated `width_m`: `max_m` is only a stopgap — for a
   *  diorama the width of the room rectangle, for a building/an area the
   *  boundary width (`extent_m`, since v6 no. 3). The UI is meant to ask for
   *  calibration. */
  width_estimated?: boolean
  // `walk_y_auto` existed until 2026-07-28: the walking height MEASURED from
  // the mesh, which silently filled an empty dial. There is no automation left
  // that aligns models — the admin sets walk_y and everything else is computed
  // from that base value.
  /** Area locations (plan-area-locations.md): world polygons cut out of THIS
   *  model — the building's floor plan plus the outlines of placed indoor
   *  rooms outside it. The model stays standing in the interior view, and the
   *  recipe's own interior stands in the holes. Only on the building spec,
   *  only with `map3d.area_model`. GLB mesh extras `interior_cutout_padding_m`
   *  extend the cut around thick walls/frames, in scaled model metres. */
  cutouts?: [number, number][][]
  /** WHAT FILLS THIS PLACEMENT'S TEXTURE SLOTS (v5). The KEY is a SLOT NAME:
   *  a slot IS a material of the mesh, and its name is that material's name
   *  with the optional `slot_` prefix taken off (`props.detect_slots` —
   *  material `slot_picture_1` is the slot `picture_1`, material `glass` is
   *  the slot `glass`). The value is either a picture (`image`, a same-origin
   *  gallery URL) or a look (`preset`, today only `glass`). The prop-wide
   *  half follows the prop's primary mesh, but a picture VARIANT hangs on
   *  its own copied mesh and keeps its values until that copy is taken again
   *  (ruling R15) — so a key may name a material the current primary no
   *  longer has. A renderer matches names and ignores what it cannot find;
   *  it asks nothing. Absent = the prop renders as it was modelled.
   *  `applySlotMaterials` (@anima/scene-render) is the ONE routine that
   *  writes it — it clones the material per placement, because the model
   *  cache shares one group between all of them. */
  slots?: SceneSlotValues
  /** Prop placements with a DEPTH CUT (§ B2 addendum 2026-08-23): the finished
   *  cutting plane in the payload's own world metres — half a table against
   *  the wall, without a second prop in the library. Absent = uncut. The
   *  renderer builds ONE `THREE.Plane` from it and hands it to the material
   *  (`applyDepthCut`); it recalculates nothing. */
  cut_plane?: SceneCutPlane
}

/** The filled texture slots of one placement, keyed by SLOT NAME (v5) — the
 *  material's name without its `slot_` prefix, which is what the store keys by
 *  and what `applySlotMaterials` derives from the material it is looking at.
 *  Exactly one of the two fields is set per entry — the server has already
 *  decided which by the slot's kind, so a renderer never has to. */
export type SceneSlotValues = Record<string,
  { image?: string; preset?: string }>

/** A half-space plane in the world metres of the scene payload. What is KEPT is
 *  where `normal·p + constant >= 0` — three.js' own `Plane` convention, so that
 *  the two fields become exactly one constructor call. */
export interface SceneCutPlane {
  normal: [number, number, number]
  constant: number
}

/** A PLACE of the location (plan-posen-plaetze.md § 4, payload § B): a
 *  marker names a place TYPE (`group` — the pose vocabulary it speaks), not a
 *  clip. Who sits on it is the server's decision and rides in the character's
 *  worldmap row (`place: {id, slot}`); a renderer looks the marker up by `id`
 *  and draws the figure on the named slot — it chooses nothing. */
export interface SceneMarker {
  room_id: string
  /** Stable marker id; for a prop marker `"<placement.id>/<marker.id>"`. */
  id: string
  /** Place type: a pose-catalog group key. The catalog owns the vocabulary
   *  (today `seat`, `lie`, `ground`, `stand`) — nothing here may assume a
   *  fixed set, an admin may add one. */
  group: string
  /** Human label the server composed for this place (placement label or the
   *  group's own). */
  label: string
  /** How many figures the place takes — `slots.length`. */
  capacity: number
  /** The anchor point in the payload's world metres. */
  at_world: [number, number]
  /** One point per unit of capacity, `spacing_m` apart across the facing;
   *  capacity 1 ⇒ `slots == [at_world]`. Nothing downstream computes a slot. */
  slots: [number, number][]
  /** The SURFACE the marker names (seat, mattress, floor). */
  y_world: number
  /** How far BELOW that surface the figure root sits, in world metres
   *  (2026-07-28). A seated body touches at the buttocks, not at the feet —
   *  how deep is a property of the place type, composed by the server from
   *  the group's `root_drop`. Absent/0 = the root lies on the surface. Every
   *  renderer subtracts it AFTER it knows the surface. */
  root_offset?: number
  facing?: number
  /** Lean of the figure in degrees (±90), AFTER the facing in the figure's
   *  own frame: `tilt` = head up/down, `roll` = sideways. Without the two a
   *  figure can only stand upright — lying askew on the sand was impossible
   *  (user finding 2026-07-28). Absent = 0. */
  tilt?: number
  roll?: number
  /** PROP MARKERS ONLY (2026-08-28): the ANCHOR of the placement this marker
   *  sits on, in the same world metres as `at_world` — and the identical
   *  number the prop's own `models[]` entry carries as `anchor`. Two jobs:
   *  it is the point the marker's storey-0 terrain lift is sampled at (one
   *  prop, one ground — a seat lifted at its own point sinks into a bench
   *  standing on a slope), and it is the only link marker → mesh in the
   *  payload, since `models[].id` is the PROP id and is shared by every copy
   *  of it. Absent on a room marker, which has no placement. */
  anchor?: [number, number]
  /** ROOM MARKERS ONLY (2026-08-29): the room this marker belongs to gets a
   *  DIORAMA model (`models[]` with `role: "room"` and the same `room_id`),
   *  and that model is this place's click target — the furniture the place
   *  sits on is part of it and has no placement of its own. Absent (never
   *  `false`) when the room has no diorama. */
  diorama?: true
  source: 'room' | 'prop'
}

/** The shared colour vocabulary of both renderers — no hex constants here. */
export interface SceneStyle {
  wall_color: string
  floor_color: string
  glass_color: string
  glass_opacity: number
  /** Colour of a `leaf` piece — the door itself. Opaque and dark, so a door
   *  reads as a door against `wall_color`. Callers keep a fallback: an older
   *  payload does not carry it. */
  door_color?: string
  upper_wall_opacity: number
  upper_floor_opacity: number
  room_palette: string[]
  /** Only set when the scene has an elevator — callers need fallbacks. */
  elevator_frame_color?: string
  elevator_pad_color?: string
  elevator_cabin_color?: string
  elevator_cabin_opacity?: number
  elevator_glass_opacity?: number
  /** Colour of every piece of a staircase (`stair_*`) that carries no
   *  `texture_kind`. A staircase is masonry, not machinery — warm stone rather
   *  than the elevator's cold grey, so the two vertical connections read
   *  apart at a glance. Callers keep a fallback: an older payload does not
   *  carry it. */
  stair_color?: string
}

/** An opening in a room edge, already normalised to edge INDICES in the payload
 *  (the editor type `RoomOpening` additionally knows 'N'|'S'|'E'|'W' and
 *  therefore stays in the admin). Purely informational in the 3D client: the
 *  walls already arrive split around every opening as `walls`. */
export interface SceneOpening {
  /** edge INDEX into outline (edge i = point i -> i+1) */
  edge: number
  /** 0..1 ALONG the directed edge (centre of the opening) */
  at: number
  width_m: number
  height_m: number
  /** sill height in metres — door = 0, window ≈ 0.9 */
  sill_m: number
  /** "window" | "door" | "passage" — the vocabulary is open per the contract */
  type: string
  /** target of the connection: room id or 'outside' */
  to?: string
  prop_id?: string
  /** opening mirrored from the neighbouring room (purely informational) */
  mirrored?: boolean
}

/** Room vocabulary in PLAN FRACTIONS — what the 2D editor needs for DRAWING;
 *  in the 3D client only a room directory (storey, outdoor flag). */
export interface SceneRoom {
  ambience?: { daylight: number; tint: string | null }
  room_id: string
  level: number
  always_visible: boolean
  outline: [number, number][]
  openings?: SceneOpening[]
  /** Area locations: this outdoor room lies ON the model surface instead of
   *  being built — there is neither a plate nor walls, so centre, rectangle and
   *  height (all world metres) come from here. Absent = a normal room. */
  overlay?: {
    centre: [number, number]
    rect: { x: number; z: number; w: number; d: number }
    y: number
  }
}

/** THE ANCHOR OF ONE STOREY CORRIDOR (§ A13b, § B1 `corridors`). Every USED
 *  storey of a location carries a reserved corridor room `__floor__<level>`,
 *  built by the same law as the ground room: what is not a room on that storey
 *  is its corridor. It is the complement of the storey's rooms, so it has no
 *  layout — no outline, no rectangle, no openings — and therefore no centre a
 *  client could read out of a floor plan.
 *
 *  `anchor` IS that centre, server-computed and deterministic (lift stop →
 *  stair pad → the freest point of a 0.5 m raster → the plan centre plus the
 *  finding `corridor_without_floor`), in the same scene metres as
 *  `markers[].at_world`. **The client places corridor figures here and never
 *  computes a point of its own**; lift and staircase lead to the same spot.
 *
 *  A corridor is recognised by `is_floor` / `level` of the player payload
 *  (§ A14) and by this block — NEVER by the reserved id, which stays the
 *  server's business exactly as the ground room's does. */
export interface SceneCorridor {
  /** The corridor room's id — used as a key, never parsed. */
  room_id: string
  /** The storey this corridor is the complement of. */
  level: number
  /** Scene metres [x, z], same frame as `markers[].at_world`. */
  anchor: [number, number]
  /** THE RESOLVED STOREY FOOTPRINT the anchor was measured on, same frame and
   *  same metres, without a closing duplicate point. A point inside it and in
   *  none of the storey's rooms is in this corridor — the containment test the
   *  client cannot do from `plates`, because storey 0 draws none (E5a) and the
   *  ground-floor hallway is exactly where the question comes up. */
  outline: [number, number][]
}

/** ONE walkable threshold — a door or passage, served as a finished
 *  primitive (plan-betreten-und-tueren.md § 4.1). It is exactly the gap the
 *  opening cuts out of the wall, in WORLD metres around the tile centre and
 *  with the tile rotation already applied, like every other scene coordinate.
 *
 *  The consumer rule is: **recompute nothing.** No edge clamp, no
 *  `width_m × k`, no measuring a contour gap back out of two wall pieces.
 *  Whoever draws a threshold, walks a figure through one or samples the floor
 *  at a door reads THIS. */
export interface SceneDoorway {
  level: number
  /** Middle of the CLEAR opening. */
  at_world: [number, number]
  /** Unit direction of the wall — the threshold runs ALONG it. */
  along: [number, number]
  /** Which walkable opening this is: a `door` has a LEAF in its hole, a
   *  `passage` is an open gap (2026-08-25). */
  type?: 'door' | 'passage'
  /** Clear width, already clamped to the wall edge. */
  width_m: number
  /** Clear height, already clamped to the wall — `base_y + height_m` is where
   *  the LINTEL over this gap starts (its own `walls` entry). */
  height_m: number
  /** Foot of the wall the gap belongs to. */
  base_y: number
  /** The rooms it connects: 2 = party wall, 1 = door to the outside, and
   *  since § A13b a third reading — room + the CORRIDOR of its storey: a door
   *  nobody linked, on a storey that has a corridor, leads into that corridor
   *  instead of out of the building (so `outside` is false and the hull keeps
   *  its skin).
   *  `rooms[0]` owns the wall this entry was cut out of — except on a HULL
   *  door (see `hull`), where it is the wall-less corridor the door opens
   *  into. The GROUND room never appears — it has no walls, and `outside`
   *  already says so. */
  rooms: string[]
  /** true = leads out of the building (onto the ground). */
  outside: boolean
  /** true = this threshold was cut out of the BUILDING OUTLINE itself and not
   *  out of a room wall (§ A13c, `map3d.hull_openings`): a hallway has no
   *  walls, so a ground floor whose front is all hallway carries its front
   *  door here. Then `rooms` holds exactly the storey's corridor, `outside`
   *  is true, and `along` is the direction of the outline EDGE (a→b) rather
   *  than of a room wall. Absent on every room door. */
  hull?: boolean
  /** Unit normal pointing AWAY from the building, in the same frame as
   *  `along` — shipped on a hull door (§ A13c), because no room was pierced
   *  whose hull a consumer could read the outward side off. Absent on a room
   *  door, where the outward side is `(along.z, -along.x)` by construction. */
  outward_normal?: [number, number]
}

/** A finding the SERVER made about this location (plan-betreten-und-tueren.md
 *  § 4.3) — something it refused to repair silently. Both surfaces only
 *  DISPLAY it: the floor-plan editor at the affected place, the 3D client as a
 *  hint. Neither re-derives the rule, and neither invents a repair.
 *
 *  `kind` is the stable key (`no_building_entrance` = a hull with rooms but no
 *  door leading outside — the old "one door mid in the south wall" fallback is
 *  gone; `rooms_without_layout` = a contour whose rooms ALL lack a layout, so
 *  nothing is composed inside it at all; `openings_without_walls` = rooms with
 *  drawn openings whose walls are switched off, so none of them is built;
 *  `boundary_self_intersection` = the drawn location boundary crosses itself,
 *  so inside/outside is ambiguous (v6 Nr. 1); `room_outside_boundary` = a
 *  room's floor plan reaches out of that boundary (v6 Nr. 9)).
 *  `message` is the server's English wording; a surface may translate a kind
 *  it knows and falls back to this text. Numbers never sit in `message` — it
 *  is translated as a whole sentence — so they come as their own fields
 *  (`room_count`, `room_ids`). */
export interface SceneProblem {
  kind: string
  location_id?: string
  room_id?: string
  message: string
  /** `rooms_without_layout`: how many rooms the location has.
   *  `openings_without_walls` / `room_outside_boundary`: how many rooms are
   *  affected. */
  room_count?: number
  /** `room_outside_boundary` / `room_outside_level_outline`: which rooms
   *  stick out, in recipe order. */
  room_ids?: string[]
  /** The STOREY a finding is about — `room_outside_level_outline` and
   *  `stair_outside_level_outline` (both of which only a building that
   *  narrows as it rises can earn), `corridor_without_floor` (§ A13b) and
   *  the two hull-door kinds `hull_opening_without_corridor` /
   *  `hull_opening_off_the_outline` (§ A13c). */
  level?: number
  /** `hull_opening_off_the_outline` (§ A13c): the outline edge the door names
   *  and the storey's footprint does not have. */
  edge?: number
  /** `elevator_outside_level_outline`: the storeys the shaft misses. */
  levels?: number[]
  /** `'editor'` = a FURNISHING finding (`app/core/furnish_findings.py`,
   *  2026-10-20: `prop_outside_room`, `wall_prop_on_floor`,
   *  `wall_prop_facing_wall`, `wall_prop_off_wall`,
   *  `ceiling_prop_through_ceiling`, `ceiling_prop_not_hanging`,
   *  `prop_in_doorway`, `prop_in_elevator`, `prop_without_model`) — shown in
   *  the floor-plan editor, never toasted to a player. Absent = a building
   *  finding (`room_unreachable` among them). */
  scope?: 'editor'
  /** Furnishing findings: the placements concerned (`layout.props[].id`)
   *  and their prop names, in the same order. */
  prop_ids?: string[]
  prop_names?: string[]
}

/** Gate at the LOCATION edge (§ B1 Nr. 13) — a pass-through in a fenced
 *  plot. Pure geometry, metres in the scene frame around the anchor pin like
 *  every other scene coordinate; `inward` is the measured inward unit normal
 *  of that edge.
 *
 *  SINCE v6 `edge` is the 0-based INDEX of the boundary polygon's edge
 *  (edge i = point i -> i+1) — the letters N/E/S/W are gone with the square,
 *  and so is the tile rotation that used to turn them (v6 Nr. 15).
 *
 *  the former browser 3D scene rendered the locked threshold marks of the
 *  detail scene from these;
 *  the ENTRY offer reads the world-metre twin on the worldmap row
 *  (`locations[].openings`, § A1.3). The admin preview renders neither. */
export interface SceneBoundaryOpening {
  /** boundary EDGE INDEX (edge i = point i -> i+1) */
  edge: number
  at_world: [number, number]
  width_m: number
  /** "passage" today — vocabulary open, like room openings */
  type: string
  inward: [number, number]
}

// THE SCENE'S OWN 17 x 17 RELIEF IS DELETED ("Ein Boden" E5a, decision 1 of
// the plan): `SceneTerrain`, the `terrain` block of the payload, `map3d.relief`
// and `layout.relief_flat` are gone without a replacement rail. A location has
// no height field of its own any more — local relief is authored through the
// map's HEIGHT AREAS, and the one ground under everything is `h_final`
// (§ A16). With it went `sampleTerrain`/`drapeGeometry`/`TERRAIN_CELLS` and the
// grid mesh they draped over (`subdivideOnGrid`/`gridStepFor`): nothing is
// draped any more, so nothing needs cutting on a lattice.

export interface ScenePayload {
  signature: string
  rooms: SceneRoom[]
  /** THE FOOTPRINT of the location as a closed polygon in the scene frame
   *  (metres around the anchor pin, contract v6 Nr. 1/Nr. 4) — the drawn
   *  `map3d.boundary`, or the reference square as its four corners. Absent for
   *  a location without an area. Same points the world map draws; nothing
   *  transforms them a second time. */
  boundary?: [number, number][]
  /** World size of the reference square: the ONE number that turns every
   *  fraction of this payload into metres. Since E4 it IS the footprint edge
   *  (`plan_width_m`, § A1.1) — no default, no tile. Never replace it with a
   *  constant — that was exactly the 8 that let floor plan and model drift
   *  apart. */
  extent_m: number
  /** World metres per REAL metre — CONSTANT 1 since E4 (extent_m ==
   *  plan_width_m, § A1.8). The field stays in the payload so the ×k in the
   *  render chains keeps computing the right thing; it is no longer a dial
   *  and nothing may branch on it. */
  k: number
  storey_m: number
  levels: { level: number; floor_y: number }[]
  style: SceneStyle
  /** THE FLOORS OF THE DECLARED STOREYS ONLY (E5a): upper storeys and
   *  basements. Storey 0 has none — its floor is the terrain and its material
   *  is the layer bake; what is left of it is `floor_plan`. */
  plates: ScenePlate[]
  /** The storey-0 rooms as polygons + floor kinds (E5a, § A16.9) — always
   *  present, empty for a location without a level-0 room. */
  floor_plan: SceneFloor[]
  walls: SceneWall[]
  extras: SceneExtra[]
  /** THE STAIRCASES AS DATA (addendum "Treppen v2") — always present, empty
   *  for a location without a flight. The boxes of the same flights are in
   *  `extras`; what a consumer reads to route, to walk or to draw a plan
   *  symbol is this block. */
  stairs: SceneStairs[]
  models: SceneModelSpec[]
  figures: { base_height_m_world: number; stand_clearance: number }
  markers: SceneMarker[]
  /** Every walkable threshold of the location (§ 4.1) — always present, empty
   *  when the location has no door at all. */
  doorways: SceneDoorway[]
  /** What the server found wrong and did NOT repair (§ 4.3) — always present,
   *  empty when the location is sound. */
  problems: SceneProblem[]
  outdoor_rooms: string[]
  /** The anchor of every storey corridor (§ A13b) — always present, empty for
   *  a location without a corridor room. Sorted by level. */
  corridors: SceneCorridor[]
  /** Pass-throughs at the location edge (§ B1 Nr. 13) — only when authored. */
  boundary_openings?: SceneBoundaryOpening[]
  /** Detail mode of the LOCATION (v5.2 Nr. 10) — independent of whether a
   *  location model exists: the fade gate and the zone rules hang off this;
   *  `display: shell_area` on the building spec is merely its per-model
   *  consequence. */
  area_detail?: boolean
  // `terrain` and `natural_floor` ARE GONE (E5a, § A16.9 and § A16.1). The
  // first was the scene's own 17 x 17 relief; the second told a renderer that
  // THIS location stood on the terrain rather than on a slab — a distinction
  // that meant something only while there were two grounds. On storey 0 every
  // location stands on the terrain now, so the flag would be true everywhere
  // and say nothing.
}

