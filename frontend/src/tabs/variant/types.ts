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
  counts: Partial<Record<'new' | 'changed' | 'deleted' | 'parked', number>>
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
  /** Characters of this world without an accepted age. */
  retired: Array<{ name: string; reason: string }>
  /** Who came from the base; of these, who is retired and why; and what they came without. */
  arrived: string[]
  blocked: Array<{ name: string; reason: string }>
  missing: Record<string, Missing[]>
  /** How many characters an admin has to look at, each once. */
  to_decide: number
  /** Whose place was deleted by a sync or an undo, and who belongs nowhere since. */
  homeless: string[]
  /** How many objects are parked. */
  parked: number
}

export interface Missing { what: string; id: string; name: string }

/** GET /admin/variant/characters. `refusal` and `blocked` are English names of a reason, for t(); `why_not` is a sentence in the reader's language. */
export interface BaseCharacter {
  name: string
  state: 'waiting' | 'released' | 'arrived' | 'excluded' | 'own'
  refusal: string
  blocked: string
  /** Why nobody vouches for the age a retired one has here, itself or its leader: the base refused it, or said another one since; also when it has deleted the character. */
  age_refused: string
  linked_to: string
  secrets: number
  can_release: boolean
  why_not: string
  missing: Missing[]
  /** This world has a character of that name. */
  here: boolean
  /** The one that is here came from the base; otherwise it is one of this world's own. */
  came: boolean
  in_base: boolean
  released: boolean
  /** It is here, and the base has deleted it. */
  gone: boolean
}

export type Decidable = 'conflict' | 'own' | 'only_here' | 'hidden'
export type Change = Decidable | 'new' | 'changed' | 'deleted' | 'parked' | 'position' | 'mention' | 'stale_media' | 'held'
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
  /** In a list: what tells it from others that read the same there. */
  apart?: string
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
  /** List "held": who it waits for. `any`: one of them is enough. */
  characters?: string[]
  any?: boolean
  /** List "mention": whom these texts name. Of each value some pieces of [text, whether it is the name], and how many texts more there are. */
  names?: string[]
  texts?: Array<{ field: string; pieces: Array<Array<[string, boolean]>>; more: number }>
  /** List "position": what is wrong, the object of the base it is about, and the mark of the decision that gives the own object up. A hint that
   *  cannot be dismissed has no mark. */
  what?: string
  other?: Named | null
  only_here_mark?: string
}

/** GET /admin/variant/parked. `id` is that of the parked row, `object_id` the one the object had. */
export interface Parked extends Omit<Named, 'id'> { id: number; object_id: string; prop_id: string }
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
  door_model: 'Door model', file: 'File', character: 'Character',
}

const TYPES: Record<string, string> = { viaduct: 'Viaduct', train_line: 'Train line', flight_path: 'Flight path' }

/** How the page calls an object. */
export const nameOf = (one: Named, t: (en: string) => string) =>
  one.type ? [t(TYPES[one.type] ?? one.type), one.name].filter(Boolean).join(': ') : one.name || one.id || '—'

/** What belongs together is one value for the server, under a name of its own. */
const GROUPS: Record<string, string> = {
  '#position': 'Position', '#plan': 'Floor plan', '#text': 'Text and lettering', '#form': 'Shape of the sign', '#mode': 'Mode of the screen', '#shape': 'Outline of the area',
  '#light': 'Light of the prop', '#files': 'Files', '#image': 'Picture', '#look': 'Looks', '#links': 'Linked characters',
}

/** The lists whose entries are objects of their own. */
const LISTS: Record<string, string> = {
  rooms: 'Rooms', 'map3d.facade_signs': 'Facade signs', npc_slots: 'NPC slots', 'layout.props': 'Props', 'layout.markers': 'Markers', 'layout.lights': 'Lights',
  items: 'Items', model_variants: 'Variants',
}

/** What names a file or an entry about files, with the name behind it. */
const LOOSE: Array<[start: string, words: string]> = [['#files.', 'File: {name}'], ['#selected.', 'Chosen model: {name}'], ['#gallery.', 'Details of the pictures: {name}']]

/** A name as it is stored: the server writes ".", "#" and "~" inside one in another way, because it joins names with a ".". */
const plain = (name: string) => name.split('.').map((one) => one === '~3' ? '' : one.replace(/~2/g, '#').replace(/~1/g, '.').replace(/~0/g, '~')).join('.')

/** What the page calls a value. `grouped`: these are words of the page; else it is the name in the record. */
export function fieldOf(kind: string, field: string, t: (en: string) => string): { words: string; grouped: boolean } {
  const said = (words: string) => ({ words, grouped: true })
  if (field === '#files' && kind !== 'file' && kind !== 'ui_file') return said(t('Model'))
  if (GROUPS[field]) return said(t(GROUPS[field]))
  for (const [end, words] of [['.#order', 'Order: {list}'], ['.#unnamed', 'Entries without an id: {list}']]) {
    const list = field.slice(0, -end.length)
    if (field.endsWith(end)) return said(t(words).replace('{list}', () => LISTS[list] ? t(LISTS[list]) : plain(list)))
  }
  for (const [start, words] of LOOSE)
    if (field.startsWith(start)) return said(t(words).replace('{name}', () => plain(field.slice(start.length))))
  return { words: plain(field), grouped: false }
}

/** The own id of an object, without those it lies in. */
export const ownId = (id: string) => (id.split('/').pop() ?? '').replace(/~1/g, '/').replace(/~0/g, '~')
