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
  /** How many objects are parked. */
  parked: number
}

export type Decidable = 'conflict' | 'own' | 'only_here' | 'hidden'
export type Change = Decidable | 'new' | 'changed' | 'deleted' | 'parked' | 'position' | 'stale_media' | 'held'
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
  open: Decided[]
  /** Decisions about something that has changed since. The comparison was made without them. */
  outdated: Decided[]
}

/** A decision as the server names it. */
export type Decided = Named & { change: Decidable; field: string }

/** One value of a row. The mark is there when the row has several: each can be decided alone. */
export interface Value { field: string; base: string | null; new: string | null; variant: string | null; reason: string; mark?: string }

export interface Row extends Named {
  fields?: string[]
  values?: Value[]
  mark?: string
  choices?: Take[]
  characters?: string[]
  /** List "position": what is wrong, the object of the base it is about, and the mark of the decision that gives the own object up. A hint that
   *  cannot be dismissed has no mark. */
  what?: string
  other?: Named | null
  only_here_mark?: string
}

/** GET /admin/variant/parked. */
export interface Parked extends Omit<Named, 'id'> { id: number; prop_id: string }
export interface Spot { place: string; place_name: string; room: string; room_name: string }

export interface Decision {
  change: Decidable
  kind: string
  id: string
  take: Take
  mark: string
  /** "" for all of the object that the list names. */
  field: string
}

export const keyOf = (change: string, one: { kind: string; id: string; field?: string }) => JSON.stringify([change, one.kind, one.id, one.field ?? ''])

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

/** What belongs together is one value for the server, under a name of its own. */
const GROUPS: Record<string, string> = {
  '#position': 'Position', '#plan': 'Floor plan', '#text': 'Text and lettering', '#form': 'Shape of the sign', '#mode': 'Mode of the screen', '#shape': 'Outline of the area',
  '#light': 'Light of the prop', '#files': 'Files', '#image': 'Picture',
}

/** The words for a value the server groups; "" for a plain field, which has its name in the record. */
export function groupOf(kind: string, field: string, t: (en: string) => string): string {
  if (field === '#files' && kind !== 'file' && kind !== 'ui_file') return t('Model')
  if (GROUPS[field]) return t(GROUPS[field])
  if (field.endsWith('.#order')) return t('Order of the entries')
  if (field.endsWith('.#unnamed')) return t('Entries without an id')
  return field.startsWith('#') ? t('File') + ' ' + field.slice(field.indexOf('.') + 1) : ''
}
