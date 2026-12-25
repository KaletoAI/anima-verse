import type { PropActionOffer } from '@anima/player-ui';
export type {
  PropActionTarget, PropActionOffer, PropActionChoice, PropActionState,
  PropActionExecution, PropActionResult,
} from '@anima/player-ui';

/** AV3D-2: placement of a room relative to the building footprint. The room
 *  markers (places) are NOT read from here — the client takes them from the
 *  scene payload's `markers[]`, finished in world metres (§ B). */
export interface RoomLayout {
  x: number;               // top-left corner (fraction 0..1)
  y: number;
  w: number;               // width/depth (fraction 0..1)
  d: number;
  level?: number;          // storey: 0 = ground floor, negative = basement
  /** Turn of the room content around the vertical axis in degrees */
  rotation?: number;
  /** Diorama model anchor as fractions of the room rectangle
   *  (added 2026-07-24); absent means centred */
  model_at?: [number, number];
  /** Diorama model height adjustment in WORLD metres; replaces
   *  the retired sidecar offset_y for rooms */
  model_offset_y?: number;
  /** Always show the room regardless of the interior view, for outdoor
   *  rooms not already represented in the building model. Default: false */
  always_visible?: boolean;
}

export interface Room {
  id: string;
  name: string;
  description?: string;
  /** "indoor" | "outdoor": outdoor rooms lie outside the building
   *  footprint and are always visible */
  indoor?: string;
  layout?: RoomLayout;
  /** The location's GROUND room (§ A13) — derived by the server, never
   *  stored; how a client recognises it without the reserved id. */
  is_ground?: boolean;
}

/** AV3D-1: optional 3D metadata of a location. */
export interface Map3dMeta {
  style?: string;   // house | tower | shop | hall | generic | ...
  floors?: number;
  /** Area location (village, lake, forest) — the model IS the ground, or
   *  (in detail mode) a shell that fades out. For the panel: rooms are
   *  zones there, not chambers. */
  area_model?: boolean;
  color?: string;   // base colour of the facade, e.g. "#8fa3b0"
  // `rotation` — the building yaw around the up axis — is GONE with contract
  // v6 Nr. 10: the model sidecar's own orientation fix (`fix_euler` y) already
  // turns the mesh around that very axis, and the location itself is turned
  // by its anchor pin (§ A1.1).
  // `size` — the model's share of the reference square — is GONE with v6
  // Nr. 3: every model scales through its declared real width in metres.
  /** AV3D-12: the drawn building floor plan — polygon points as fractions of
   *  the reference square (`plan_width_m`), closed automatically. The client
   *  renders floor and walls per used storey from it (door on the ground
   *  floor). */
  outline?: [number, number][];
  /** AV3D-12: elevator position (fraction of the reference square) — placed
   *  automatically on every storey; figures use it to change floors. */
  elevator?: [number, number];
  /** Storey height in REAL metres. Default 3. */
  storey_height_m?: number;
  /** THE FOOTPRINT (contract v6 "Gebiete"): the drawn outline as a closed
   *  point sequence `[x, z]` in LOCAL METRES around the pin, clockwise in map
   *  view, at most 64 points. Concave outlines are allowed. Absent = the
   *  location has no area at all (only a pin) — there is no square fallback. */
  boundary?: [number, number][];
  /** Width of the boundary's bounding box in metres — a DERIVED quantity since
   *  v6 Nr. 2, not a dial: the server recomputes it from `boundary` on every
   *  save. It survives because the consumer contracts (load radius, viewport,
   *  backdrop, texture repeat) are written in terms of it; in the scene payload
   *  it is `extent_m`, and k = 1 — a world metre IS a real metre. */
  plan_width_m?: number;
  /** Floor texture kind per storey for floor-plan plates (room recipe §7),
   *  with string level keys: {"0": "parquet", "-1": "stone"} */
  level_floors?: Record<string, string>;
  /** Authored pass-throughs at the LOCATION edge (§ B1 Nr. 13), as the world
   *  editor stores them and the server sanitises them
   *  (`map3d_sanitize._sanitize_map3d`): the key exists only when at least one
   *  valid entry survived, so a present, non-empty list IS the statement
   *  "this place has authored ways in".
   *
   *  AUTHORING DATA, not render data: the finished pass-throughs come off the
   *  worldmap row (`MapLocation.openings`, § A1.3) in world metres, and that
   *  is the ONE list anything geometric reads. Nothing anchors an opening from
   *  this raw form — the server does it, for every location, scene or no
   *  scene. */
  boundary_openings?: BoundaryOpeningMeta[];
}

/** One authored boundary opening as `map3d` stores it: `edge` the 0-based
 *  INDEX of the boundary edge it sits on (edge i = point i -> i+1, contract v6
 *  Nr. 5), `at` a fraction along that edge, `width_m` in world metres. */
export interface BoundaryOpeningMeta {
  edge: number;
  at: number;
  width_m: number;
  type?: string;
}

/** One authored boundary gate as the WORLDMAP row delivers it
 *  (§ A1.3, contract v6): computed by the server with the very function the
 *  entry gate of `POST /play/pos` measures with
 *  (`boundary_entry.opening_world_frames`), so offer and crossing cannot
 *  drift. Everything here is WORLD metres — the client adds no pin, applies no
 *  rotation and derives no normal of its own. */
export interface MapOpening {
  /** boundary EDGE INDEX (edge i = point i -> i+1) */
  edge: number;
  /** the gate point, world metres */
  at_world: [number, number];
  /** inward unit normal at that point, world axes (x east, z south) */
  inward: [number, number];
}

/** One row of `/play/worldmap → locations` (§ A12, metre world).
 *
 *  Deliberately SLIM: the map builds a footprint from it and nothing else.
 *  Everything the detail scene needs comes from the scene recipe, and the
 *  fields the grid world carried here (terrain/surface_kind) are not in the
 *  payload any more. */
export interface MapLocation {
  id: string;
  name: string;
  /** Centre of the footprint in world metres; `null` = unplaced. */
  pos_x: number | null;
  pos_z: number | null;
  /** Footprint rotation in degrees (world-map convention, § A1.1). */
  yaw_deg: number;
  /** THE FOOTPRINT as a polygon in LOCAL METRES around the pin (v6 "Gebiete").
   *  A legacy square arrives as its four synthesized corners; `null` = the
   *  location has no area. */
  boundary?: [number, number][] | null;
  /** Width of the footprint's bounding box in world metres, DERIVED from
   *  `boundary` by the server. `null` when the location has no area. */
  plan_width_m: number | null;
  /** THE authored pass-throughs, computed in WORLD metres (§ A1.3, v6). Always
   *  present; the EMPTY list is the free-boundary statement ("this place never
   *  said where its way in is"), and a non-empty one names the only ways in. */
  openings: MapOpening[];
  map3d?: Map3dMeta;  // AV3D-1 (only emitted when set)
  /** Bumps when a room layout of this location changes — a running client
   *  loads `/world/locations` once and refetches on this. */
  layout_sig?: string;
}

/** A running journey as DISPLAY state (contract § A11, since plan E6 Task 6):
 *  target, arrival, departure countdown and gait. The motion itself (route,
 *  paces, times) is the row's travel order (§ A11b), never this block. */
export interface MapTravel {
  target_id: string;
  /** Arrival on the WORLD CALENDAR as the canonical stamp
   *  `Y0002-D109T14:00:00` (§ A11) — there is no world timezone any more and
   *  no client parses this. `null` under the fog (§ A12) — the arrival time
   *  would date the hidden route. */
  eta_game: string | null;
  /** The same arrival ALREADY RENDERED by the server: `eta_hhmm` is the clock
   *  time ("14:00") the walking mark shows, `eta_label` the full calendar
   *  label ("Summer, day 17 · 14:00 · Year 3"). `null` under the fog. */
  eta_hhmm: string | null;
  eta_label: string | null;
  /** Only the avatar's journey identity; legacy journeys have null. */
  journey_id: string | null;
  /** REAL seconds until the figure STARTS walking — it is standing up until
   *  then (`activity_animation` carries the clip it plays for that). `null`
   *  once the journey is under way, which is the ordinary case. */
  starts_in_s?: number | null;
  /** The GAIT the server decided at the journey's start (§ A11,
   *  `travel_engine.journey_gait`): "run" when the journey's nominal pace is
   *  ≥ 1.5 × the world's walking pace. The figure plays the RUN pose's clip
   *  family then, the WALK pose's otherwise — the ground still decides first
   *  (swimming, crawling). Not thinned under the fog. Absent from an older
   *  server = walk. */
  gait?: 'walk' | 'run';
}

export interface MapCharacter {
  name: string;
  location_id: string;
  /** Free metre point of the figure, or `null` when it has none (its
   *  location is unplaced). Clients place the figure BY `pos` and only fall
   *  back to the location centre when it is null. */
  pos: { x: number; z: number } | null;
  /** Optional authoritative facing in radians; older servers do not publish it. */
  yaw?: number | null;
  /** Report that produced this point; null for every other writer. */
  pos_origin: { session: string; seq: number } | null;
  /** AV3D-6: Authoritative animation category of the current activity */
  activity_animation?: string;
  /** Clip-set fallback chain, e.g. ["lady","female"] */
  animation_sets?: string[];
  animation_set?: string;
  /** Body height in cm; determines the 3D figure scale */
  height_cm?: number;
  room_id?: string;   // AV3D-8
  mood?: string;      // AV3D-8
  activity?: string;
  movement_target_id?: string;
  movement_target_name?: string;
  /** running journey (§ A11); null/absent when the character is not travelling */
  travel?: MapTravel | null;
  /** running PAIR interaction (§ A8a); null/absent when there is none */
  interaction?: MapInteraction | null;
  /** Party follower (plan E6 decision 10): the leader it walks behind and its
   *  slot in the row; null when the leader's row is not in the payload, absent
   *  on every row that is no follower. */
  follow?: { leader: string; slot: number } | null;
  /** The place the SERVER seated this character on (plan-posen-plaetze.md
   *  § 4): the client draws the figure on that slot (looked up by `id` in
   *  the room's markers) and chooses nothing. `x`/`z` are WORLD metres from
   *  the server (the scene payload's marker slots are tile-local; for a
   *  pair the point is the place's centre, its anchor). */
  place?: {
    id: string; slot: number | 'pair'; x: number; z: number; facing?: number; room_id: string;
  } | null;
  avatar_url?: string;
  /** Change key of the 3D MESH the server would serve for this character
   *  (§ A11a) — the very string `GET /characters/<name>/model3d` reports as
   *  `model.signature`. Same job as `terrain_sig`/`height_sig` one level up:
   *  while it matches what the figure library already holds, there is
   *  nothing to fetch. Absent = this character has no mesh store (or an
   *  older server) — then nothing is polled for it at all. */
  model_sig?: string;
  model_rev?: string;
  motion?: MotionPayload;
  /** Icons behind the name (plan-intim-privatsphaere.md, part E): packages
   *  contribute them on the server (`name_badges`), `title` is already in the
   *  avatar's language. Absent = none. */
  badges?: NameBadge[];
  /** The `travel_speed` rule factor the AVATAR moves with (§ A11 character
   *  row): the client walks AND runs its own figure at that multiple of
   *  `WALK_SPEED` (1.5 m/s; it runs at 3.5 m/s), and `POST /play/pos` judges the reports with the same
   *  number. Only on the avatar's row; null on every other. */
  travel_speed_factor?: number | null;
  /** Move clips the character's active STATES replace (`{walk?, run?}`, clip
   *  kinds) — played instead of the WALK/RUN pose's clip while the figure
   *  moves on foot; the ground's swim/crawl keep precedence, and a figure
   *  without the kind plays its normal clip. Absent = no override. */
  locomotion?: LocomotionOverride;
}

/** The move clips a state replaces (worldmap character row, `locomotion`). */
export interface LocomotionOverride {
  walk?: string;
  run?: string;
}

/** One icon behind a character's name — name tag and chat address chip. */
export interface NameBadge {
  icon: string;
  title: string;
}

/** A pair interaction as the server states it (§ A8a): two characters play
 *  the two halves of one pair clip (`<kind>__a` / `<kind>__b`) at ONE anchor,
 *  in lockstep on the scene clock of their ORDER (§ A11b) — this block is game
 *  state only and carries no clock. The clip frame has its origin at the anchor
 *  and +X pointing from A to B; a figure stands at
 *  `anchor + R_y(yaw) · clipRoot` (three.js Y rotation) and its root is
 *  turned by `yaw` — the body's facing inside the clip comes from the clip. */
export interface MapInteraction {
  id: string;
  /** the running SCENE it plays in: the interaction id, or the furniture run's execution id — what the channel
   *  readout reports name (`POST /play/scene/readouts`, `game/readoutReports.ts`) */
  scene_id?: string;
  kind: string;
  /** this figure's own clip role */
  role: 'a' | 'b' | 'c' | 'd' | 'e';
  /** every role -> its character, this figure included (G2b) */
  members: Record<string, string>;
  anchor: {
    x: number; z: number; yaw: number;
    /** The PLACE (marker id in the pair's room) the anchor sits on — the
     *  server seated the pair there and the anchor is its centre; the client
     *  draws the figures at that place's slot height. `null` when the pair
     *  met halfway on the ground. */
    place_id?: string | null;
  };
  /** the clip's own length; with `loop` it repeats (phase mod this), without
   *  it the clip holds its last frame */
  clip_duration_s?: number;
  loop?: boolean;
  /** cycles a loop plays before it holds its last frame; null/missing = endless */
  loop_count?: number | null;
  /** the ALT half this figure plays instead of its role's own (G6): the clip
   *  is `<kind>__<role>~<alt>`; "" or missing = the role's own half */
  alt?: string;
}

export interface MapEvent {
  category: string;
  text: string;
}

/** Extent of the world in METRES over ALL placed locations (contract § A12) —
 *  computed BEFORE the fog filter, so the map frame does not move while one
 *  discovers. A location with a scale anchor contributes its whole footprint
 *  box, one without it only its centre point. `null` when nothing is placed. */
export interface WorldBounds {
  min_x: number;
  min_z: number;
  max_x: number;
  max_z: number;
}

/**
 * One instant on the WORLD CALENDAR, rendered by the server (§ A11,
 * plan-game-calendar): seasons and days instead of a real date, and no
 * timezone anywhere. The client displays these fields and reads
 * `hour_fraction` for the sun — it never parses `canonical`.
 */
export interface GameTimeInfo {
  /** sortable stamp `Y0002-D109T14:00:00` */
  canonical: string;
  total_seconds: number;
  year: number;
  day_of_year: number;
  season: string;
  season_name: string;
  day_of_season: number;
  hour: number;
  minute: number;
  /** hour of day 0..24 as a fraction — what the sun position is set from */
  hour_fraction: number;
  /** e.g. "Summer, day 17 · 14:23 · Year 3" — clock part ALWAYS 24h; this is
   *  the string prompts and logs read. Show `label_display` instead. */
  label: string;
  /** "HH:MM" — 24h, like `label`. */
  time: string;
  /** `label` with the clock part in the configured display format
   *  (`server.time_format`, e.g. "Summer, day 17 · 2:23 PM · Year 3"). */
  label_display: string;
  /** `time` in the configured display format, e.g. "2:23 PM". */
  time_display: string;
  is_night: boolean;
  day_bucket: string;
}

export interface WorldMap {
  /** Monotonic payload ages in milliseconds, measured on the server. */
  sync: { clock_age_ms: number; build_ms: number };
  locations_rev: string;
  avatar: string;
  current_location_id: string;
  /** Only what the avatar knows — unless this is the admin's unfiltered view
   *  (`?all=1`, § A12). */
  locations: MapLocation[];
  characters: MapCharacter[];
  events_by_location: Record<string, MapEvent[]>;
  /** The WORLD CLOCK this payload was computed with — the instant every
   *  journey above was placed on, handed over ready to render. The sun takes
   *  its hour from `hour_fraction` HERE (one source, no extra poll); nothing
   *  in the client derives a game hour itself. */
  game_time?: GameTimeInfo;
  /** Game seconds per real second; zero freezes secondary dynamics. */
  game_rate?: number;
  /** § A12; `null` when nothing is placed */
  world_bounds: WorldBounds | null;
  /** Signature of the painted terrain (areas + world type rows). When it
   *  changes, `/play/terrain` is refetched — the poll carries the sig so the
   *  terrain itself needs no polling of its own. */
  terrain_sig: string;
  /** Signature of the world RELIEF (§ A16), the same trigger one step further:
   *  when it changes, `/play/heightfield` is refetched and the ground is
   *  draped again. Missing (an older server) means a flat world. */
  height_sig?: string;
  /** `true` = this is the filtered view, so unknown places stay hidden.
   *  `false` = the admin's unfiltered view (`?all=1`).
   *
   *  THE VEIL DRAWS ON IT AGAIN (plan-fog-schleier-v2, 2026-08-24): a view in
   *  which nothing is withheld gets no haze either — hazing it would be the
   *  picture of a rule that is not running. What the server DOES withhold
   *  still simply has no row here. */
  fogged: boolean;
  /** Signature of the avatar's EXPLORATION MEMORY (§ A12) — the same trigger
   *  shape as `terrain_sig`: when it moves, `GET /play/explored` is refetched
   *  and the veil opens over the newly walked cells. `""` without a taken-over
   *  character, and missing on an older server (which is the same state: no
   *  memory to draw on). */
  explored_sig?: string;
  /** The two WALK LIMITS the server judges every reported point with
   *  (`game.max_step_height_m` / `game.max_slope_deg`, § A12/§ A15). The
   *  client mirrors the height gate with them so the figure never walks into
   *  a refusal it could have seen coming; missing (an older server) means the
   *  built-in defaults 0.4 m / 40° apply. */
  max_step_height_m?: number;
  max_slope_deg?: number;
  /** The far backdrop (§ A17) — the mountain silhouette at the world's
   *  horizon, pure scenery. MISSING MEANS OFF, and that is also what an older
   *  server sends: there is no default ring. */
  backdrop?: BackdropSpec;
  /** The AUTHORED props of the world plane (§ A9a) — single objects outside
   *  any location, capped at 500 per world. NEVER FOGGED: pure decoration
   *  belongs to no place and leaks no knowledge. Missing (an older server) is
   *  the same state as an empty list. */
  world_props?: WorldPropSpec[];
  /** Signature over the FINISHED `world_props` block — the same trigger shape
   *  as `terrain_sig`: when it moves the props are rebuilt, and never
   *  otherwise. */
  world_props_sig?: string;
}

/**
 * ONE authored prop on the world plane (§ A9a).
 *
 * A placement spec, not a library record: everything about the PROP
 * (`max_m`, `fix_euler`, the tier maps) is derived by the server on every
 * poll, so a size corrected in the Props tab arrives without a rewrite.
 *
 * `bottom_y` is deliberately NOT in here — the client samples the ground under
 * `(x, z)` with its own height sampler and adds `offset_y` plus the prop's own
 * `ground_offset_m`, so a prop sticks to the relief that is really drawn.
 */
export interface WorldPropSpec {
  /** Placement id — stable, and the SEED of the variant formula (§ A9a). */
  id: string;
  prop_id: string;
  /** Library display name (debug/labels); the renderer draws no text from it. */
  name?: string;
  /** World metres. */
  x: number;
  z: number;
  /** Degrees, this contract's turning sense (§ A1.1). */
  yaw_deg: number;
  /** Metres ABOVE the sampled ground — the trim of THIS placement. */
  offset_y: number;
  /** How deep the PROP stands in the ground, in metres (±5) — a fact about
   *  the object, the same in every room and on every painted ground, derived
   *  by the server from the library record. The bottom of a row is
   *  `heightAt(x, z) + offset_y + ground_offset_m`. Absent = 0. */
  ground_offset_m?: number;
  /** Largest REAL edge of the object in metres; scaled with `measure: 'xyz'`,
   *  the one scale law of `place()` (§ B2). */
  max_m: number;
  /** Always `'xyz'` — stated so the row is a complete placement spec. */
  measure?: string;
  fix_euler: { x: number; y: number; z: number };
  /** Tier map of the PRIMARY variant (`variants === model_variants[0]`). */
  variants: Record<string, string>;
  /** Only present when the prop really HAS more than one active variant. */
  model_variants?: Record<string, string>[];
  /** Resolved index into `model_variants` — the SERVER chooses it (§ A9a). */
  variant?: number;
}

/**
 * The `backdrop` block of the worldmap payload (§ A17). The server authors it
 * (`app/core/backdrop.py`) and hands the arcs over ALREADY RESOLVED to
 * degrees — the client never translates a compass point, it draws what it is
 * given.
 */
export interface BackdropSpec {
  /** ridge height in world metres, server-clamped to [20; 300] */
  height_m: number;
  /** uint32 — the ridge is a pure function of it */
  seed: number;
  /** wrap-free ranges on the figure compass (§ A1.8, 0 = south, 90 = east):
   *  `0 <= start < 360`, `start < end <= start + 360`. The full ring is the
   *  one arc `[0, 360]`. */
  arcs: Array<[number, number]>;
}

// --- Painted terrain (`GET /play/terrain`) -----------------------------------
// The ground of the seamless world: areas drawn on the metre plane plus the
// effective type catalog they reference. NEVER withheld — terrain is always
// visible, only locations hide.

export interface AuthUser {
  id: string;
  username: string;
  role: string;
}

export type { MotionAttributeProfiles, ExtensionRigDeclaration } from '@anima/scene-render';

/** Fully resolved extension motion, independent of mesh identity. */
export interface MotionPayload {
  rev: string;
  groups: Record<string, {
    bones: string[];
    freq_hz: number;
    zeta: number;
    gravity: number;
    spill: number;
    flatten: number;
    stretch: number;
    spread: number;
    flatten_floor: number;
    length: number;
    girth: number;
    translate: number;
    sag_max_deg: number;
    spill_max_deg: number;
    head_sag: number;
    gravity_scale: number;
    gain: number;
    max_deg: number;
    axis_gain: [number, number, number];
    squash: [number, number];
    rest_deg: number;
    rest_max_deg: number;
    straighten_deg: number;
    freetext_clothing_gain: number;
  }>;
}

/** Geometry/room-marker offer. Furniture behavior comes exclusively from
 *  prop_actions; poses are legitimate room-marker poses, never furniture aliases. */
export interface PlaceOffer {
  id: string;
  label: string;
  group: string;
  capacity: number;
  free: number;
  free_slots: number[];
  poses: { key: string; label: string }[];
  prop_actions?: PropActionOffer[];
}
