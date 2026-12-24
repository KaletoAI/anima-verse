/** GET /admin/variant in a variant. */
export interface VariantState {
  variant: true
  name: string
  /** Storage folder of the base. */
  base: string
  reachable: boolean
  engine_matches: boolean
  /** Why no sync is possible, in the reader's language; "" when one is. */
  error: string
  last_sync: { action: 'create' | 'sync' | 'undo'; number: number; status: string; finished_at: string | null; error: string } | null
  counts: Partial<Record<'new' | 'changed' | 'deleted', number>>
  /** The export this world stands at, and the newest one of the base. */
  number: number
  base_number: number
  /** The base has an export this world has not taken over. */
  waiting: boolean
  automatic: boolean
  can_undo: boolean
  /** Why a sync that is there cannot be undone any more, in the reader's language; "" otherwise. */
  undo_hint: string
  running: boolean
  run_open: boolean
  /** The last sync counts, but not all of its files are in place. */
  unfinished: boolean
  lost_files: string[]
  lost_hint: string
  retired: Array<{ name: string; reason: string }>
}

export type Decidable = 'conflict' | 'own' | 'only_here' | 'hidden'
export type Change = Decidable | 'new' | 'changed' | 'deleted' | 'stale_media' | 'held'
export type Take = 'base' | 'variant'

/** A comparison the server keeps under a token; the rows are fetched page by page. */
export interface Look {
  token: string
  number: number
  groups: Array<{ change: Change; kind: string; count: number }>
}

export interface Named {
  kind: string
  id: string
  /** "" for a viaduct, train line or flight path without a label. */
  name: string
  /** Which one it is, where one kind of objects has several. */
  type?: 'viaduct' | 'train_line' | 'flight_path'
  /** What it lies in, from the outside in. */
  inside: string[]
}

export interface Preview extends Look {
  /** Decisions for the base that something stands in the way of. */
  open: Array<Named & { change: Decidable }>
  /** Decisions about something that has changed since. The comparison was made without them. */
  outdated: Array<Named & { change: Decidable }>
}

export interface Row extends Named {
  fields?: string[]
  values?: Array<{ field: string; base: string | null; new: string | null; variant: string | null; reason: string }>
  mark?: string
  choices?: Take[]
  characters?: string[]
}

export interface Decision {
  change: Decidable
  kind: string
  id: string
  take: Take
  mark: string
}

export const keyOf = (change: string, one: { kind: string; id: string }) => JSON.stringify([change, one.kind, one.id])

export const countOf = (look: Look | null, ...changes: Change[]) =>
  (look?.groups ?? []).reduce((sum, group) => sum + (changes.includes(group.change) ? group.count : 0), 0)

/** English names of the kinds of objects, for t(). */
export const KINDS: Record<string, string> = {
  place: 'Place', room: 'Room', placement: 'Prop in a room', marker: 'Marker', room_light: 'Light in a room', room_item: 'Item in a room',
  facade_sign: 'Facade sign', npc_slot: 'NPC slot', gallery_image: 'Picture of a place', place_model: 'Model of a place',
  terrain_type: 'Terrain type', terrain_area: 'Terrain area', height_area: 'Height area', world_prop: 'Prop on the map', world_light: 'Light on the map',
  scenery: 'Viaduct, train or flight', building_style: 'Building style', rule: 'Rule', prompt_filter: 'Prompt filter', template_override: 'Prompt template',
  item: 'Item', activity: 'Activity', pose: 'Pose', clip_transition: 'Clip transition', stat_override: 'Stat setting', quest: 'Quest',
  prop: 'Prop', prop_variant: 'Prop variant', config: 'World settings', world_setup: 'World setup', settings: 'World setting', ui_file: 'UI file',
  door_model: 'Door model', file: 'File',
}

const TYPES: Record<string, string> = { viaduct: 'Viaduct', train_line: 'Train line', flight_path: 'Flight path' }

/** How the page calls an object. */
export const nameOf = (one: Named, t: (en: string) => string) =>
  one.type ? [t(TYPES[one.type] ?? one.type), one.name].filter(Boolean).join(': ') : one.name || one.id || '—'
