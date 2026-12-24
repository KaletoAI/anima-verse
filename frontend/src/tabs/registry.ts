import { lazy, type ComponentType } from 'react'

const SetupTab = lazy(() => import('./setup/SetupTab').then((m) => ({ default: m.SetupTab })))
const CharactersTab = lazy(() => import('./characters/CharactersTab').then((m) => ({ default: m.CharactersTab })))
const StorytellerTab = lazy(() => import('./storyteller/StorytellerTab').then((m) => ({ default: m.StorytellerTab })))
const QuestsTab = lazy(() => import('./quests/QuestsTab').then((m) => ({ default: m.QuestsTab })))
const RulesTab = lazy(() => import('./rules/RulesTab').then((m) => ({ default: m.RulesTab })))
const StatesTab = lazy(() => import('./states/StatesTab').then((m) => ({ default: m.StatesTab })))
const ItemsTab = lazy(() => import('./items/ItemsTab').then((m) => ({ default: m.ItemsTab })))
const WorldTab = lazy(() => import('./world/WorldTab').then((m) => ({ default: m.WorldTab })))
const MapTab = lazy(() => import('./map/MapTab').then((m) => ({ default: m.MapTab })))
const SurfaceTexturesTab = lazy(() => import('./map/SurfaceTexturesTab').then((m) => ({ default: m.SurfaceTexturesTab })))
const TerrainTab = lazy(() => import('./terrain/TerrainTab').then((m) => ({ default: m.TerrainTab })))
const PropsTab = lazy(() => import('./props/PropsTab').then((m) => ({ default: m.PropsTab })))
const WorldDevTab = lazy(() => import('./world-dev/WorldDevTab').then((m) => ({ default: m.WorldDevTab })))
const SchedulerTab = lazy(() => import('./scheduler/SchedulerTab').then((m) => ({ default: m.SchedulerTab })))
const ImprovementsTab = lazy(() => import('./improvements/ImprovementsTab').then((m) => ({ default: m.ImprovementsTab })))
const IntentsTab = lazy(() => import('./intents/IntentsTab').then((m) => ({ default: m.IntentsTab })))
const EventsTab = lazy(() => import('./events/EventsTab').then((m) => ({ default: m.EventsTab })))
const MarketplaceTab = lazy(() => import('./marketplace/MarketplaceTab').then((m) => ({ default: m.MarketplaceTab })))
const ObserverTab = lazy(() => import('./observer/ObserverTab').then((m) => ({ default: m.ObserverTab })))
const MindTab = lazy(() => import('./mind/MindTab').then((m) => ({ default: m.MindTab })))
const PosesTab = lazy(() => import('./poses/PosesTab').then((m) => ({ default: m.PosesTab })))

const VariantTab = lazy(() => import('./variant/VariantTab').then((m) => ({ default: m.VariantTab })))

export type TabId =
  | 'setup'
  | 'characters'
  | 'storyteller'
  | 'quests'
  | 'rules'
  | 'states'
  | 'items'
  | 'world'
  | 'map'
  | 'terrain'
  | 'surface-textures'
  | 'props'
  | 'world-dev'
  | 'scheduler'
  | 'improvements'
  | 'intents'
  | 'events'
  | 'marketplace'
  | 'observer'
  | 'mind'
  | 'poses'
  | 'variant'

interface TabSpec {
  id: TabId
  label: string // English source — translated via t() at render time.
  Component: ComponentType
  /** Only in a world that is a variant (lib/variant.ts). */
  variantOnly?: boolean
}

export const TABS: TabSpec[] = [
  { id: 'setup', label: 'Setup', Component: SetupTab },
  { id: 'characters', label: 'Characters', Component: CharactersTab },
  { id: 'storyteller', label: 'Storyteller', Component: StorytellerTab },
  { id: 'quests', label: 'Quests', Component: QuestsTab },
  { id: 'rules', label: 'Rules', Component: RulesTab },
  { id: 'states', label: 'States', Component: StatesTab },
  { id: 'items', label: 'Items', Component: ItemsTab },
  { id: 'world', label: 'Locations', Component: WorldTab },
  { id: 'map', label: 'Map', Component: MapTab },
  { id: 'terrain', label: 'Terrain', Component: TerrainTab },
  { id: 'surface-textures', label: 'Surface textures', Component: SurfaceTexturesTab },
  { id: 'props', label: 'Props', Component: PropsTab },
  { id: 'world-dev', label: 'World Dev', Component: WorldDevTab },
  { id: 'scheduler', label: 'Scheduler', Component: SchedulerTab },
  { id: 'improvements', label: 'Improvements', Component: ImprovementsTab },
  { id: 'intents', label: 'Intents', Component: IntentsTab },
  { id: 'events', label: 'Events', Component: EventsTab },
  { id: 'marketplace', label: 'Marketplace', Component: MarketplaceTab },
  { id: 'observer', label: 'Observer', Component: ObserverTab },
  { id: 'mind', label: 'Mind', Component: MindTab },
  { id: 'poses', label: 'Poses', Component: PosesTab },
  { id: 'variant', label: 'Variant', Component: VariantTab, variantOnly: true },
]

const TAB_IDS: ReadonlySet<string> = new Set(TABS.map((t) => t.id))

export function isTabId(value: string): value is TabId {
  return TAB_IDS.has(value)
}
